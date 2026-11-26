from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    ConversationType,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunStatus,
    RunTriggerType,
)
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Conversation,
    ConversationParticipant,
    ExecutionEvent,
    Message,
    Project,
    ProviderConnection,
    SecretCredential,
)
from app.infrastructure.llm.gateway import ModelGateway, OpenAICompatibleAdapter
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.orchestration.agent_chat import evaluate_agent_handoff
from app.orchestration.policies import ParticipantAgentInfo
from app.runtime.turn_director import (
    DirectorCandidate,
    DirectorHistoryItem,
    select_next_speaker,
)

_ACTIVE_RUN_STATUSES = (
    RunStatus.QUEUED.value,
    RunStatus.RUNNING.value,
    RunStatus.AWAITING_APPROVAL.value,
    RunStatus.AWAITING_INPUT.value,
    RunStatus.AWAITING_SUBRUN.value,
)


def _format_stop_notice(reason: str, *, max_hops: int) -> str:
    if reason == "max_hops_exceeded":
        return (
            f"Diálogo entre agentes detenido al alcanzar el límite de la sala ({max_hops} "
            "turnos). Escribí un mensaje o mencioná un agente para continuar."
        )
    if reason == "repetitive_loop_detected":
        return (
            "Diálogo entre agentes detenido automáticamente al detectar repetición "
            "(protección anti-loop). Escribí para redirigir la conversación."
        )
    return "Diálogo entre agentes detenido por política de seguridad. Escribí para continuar."


async def resolve_director_gateway(
    session: AsyncSession,
    *,
    project: Project | None,
    secret_vault: SecretVault | None,
    fallback_gateway: ModelGateway | None,
    fallback_model_id: str | None,
    fallback_headers: dict[str, str] | None,
) -> tuple[ModelGateway | None, str | None, dict[str, str] | None]:
    """Resuelve el gateway y modelo rápido del Turn Director (o usa fallback)."""
    if (
        project is not None
        and project.turn_director_model_id
        and project.turn_director_model_id.strip()
    ):
        director_model = project.turn_director_model_id.strip()
        if project.turn_director_provider_connection_id:
            provider = await session.get(
                ProviderConnection, project.turn_director_provider_connection_id
            )
            if (
                provider is not None
                and provider.project_id == project.id
                and provider.is_enabled
            ):
                api_key: str | None = None
                if provider.credential_id and secret_vault is not None:
                    cred = await session.get(SecretCredential, provider.credential_id)
                    if cred is not None and cred.project_id == project.id:
                        api_key = secret_vault.decrypt(cred.encrypted_value)
                extra_headers: dict[str, str] | None = None
                if provider.provider_type == "openrouter":
                    extra_headers = {"X-Title": "Multi-Bot ADE Turn Director"}
                return (
                    OpenAICompatibleAdapter(
                        base_url=provider.base_url,
                        api_key=api_key,
                        provider_name=provider.provider_type,
                    ),
                    director_model,
                    extra_headers,
                )
        # Si hay model_id pero no provider dedicado, reutilizar el gateway actual con ese modelo
        return fallback_gateway, director_model, fallback_headers

    return fallback_gateway, fallback_model_id, fallback_headers


async def process_agent_message_handoff(
    session: AsyncSession,
    *,
    source_run: AgentRun,
    source_agent: AgentProfile,
    message: Message,
    settings: Settings,
    secret_vault: SecretVault | None = None,
    fallback_gateway: ModelGateway | None = None,
    fallback_model_id: str | None = None,
    fallback_headers: dict[str, str] | None = None,
) -> list[str]:
    """Evalúa y encola el siguiente turno agente→agente con el enfoque híbrido."""
    if not source_run.conversation_id:
        return []
    if source_run.trigger_type == RunTriggerType.DELEGATION.value:
        return []

    conv = await session.get(Conversation, source_run.conversation_id)
    if conv is None or conv.type != ConversationType.GROUP.value or not conv.allow_agent_to_agent:
        return []

    participant_ids = list(
        (
            await session.execute(
                select(ConversationParticipant.participant_id)
                .where(
                    ConversationParticipant.conversation_id == conv.id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                )
                .order_by(ConversationParticipant.joined_at.asc())
            )
        )
        .scalars()
        .all()
    )
    if len(participant_ids) < 2:
        return []

    db_agents = (
        await session.execute(
            select(AgentProfile).where(AgentProfile.id.in_(participant_ids))
        )
    ).scalars().all()
    agents_by_id = {a.id: a for a in db_agents}
    participants = [
        ParticipantAgentInfo(
            id=agents_by_id[aid].id,
            slug=agents_by_id[aid].slug,
            is_enabled=agents_by_id[aid].is_enabled,
        )
        for aid in participant_ids
        if aid in agents_by_id
    ]

    corr_runs = (
        await session.execute(
            select(AgentRun)
            .where(AgentRun.correlation_id == source_run.correlation_id)
            .order_by(AgentRun.created_at.asc())
        )
    ).scalars().all()

    chain_cancelled = any(
        r.status == RunStatus.CANCELLED.value or r.cancel_requested_at is not None
        for r in corr_runs
    )

    active_runs = (
        await session.execute(
            select(AgentRun.agent_id).where(
                AgentRun.conversation_id == conv.id,
                AgentRun.id != source_run.id,
                AgentRun.status.in_(_ACTIVE_RUN_STATUSES),
            )
        )
    ).scalars().all()
    active_agent_ids = set(active_runs)

    previous_sender_messages = [
        r.result_text
        for r in corr_runs
        if r.id != source_run.id and r.agent_id == source_agent.id and r.result_text
    ]

    effective_max_hops = max(1, min(conv.max_agent_hops, settings.max_agent_hops_hard_limit))

    decision = evaluate_agent_handoff(
        conversation_type=ConversationType(conv.type),
        allow_agent_to_agent=conv.allow_agent_to_agent,
        message_type=MessageType(message.message_type),
        content=message.content,
        sender_agent_id=source_agent.id,
        sender_agent_slug=source_agent.slug,
        participants=participants,
        source_depth=source_run.depth,
        max_agent_hops=conv.max_agent_hops,
        max_agent_hops_hard_limit=settings.max_agent_hops_hard_limit,
        active_agent_ids=active_agent_ids,
        chain_cancelled=chain_cancelled,
        previous_sender_messages=previous_sender_messages,
        max_targets_per_message=settings.max_agent_mentions_per_agent_message,
        similarity_threshold=settings.agent_chat_similarity_threshold,
    )

    if decision.route == "stop":
        if decision.should_notify_user:
            session.add(
                ExecutionEvent(
                    project_id=source_run.project_id,
                    run_id=source_run.id,
                    event_type="agent_handoff_blocked",
                    payload_json={
                        "reason": decision.reason,
                        "ignored_mentions": decision.ignored_mentions,
                        "source_depth": source_run.depth,
                        "max_agent_hops": effective_max_hops,
                    },
                )
            )
            session.add(
                Message(
                    conversation_id=conv.id,
                    sender_type=MessageSenderType.SYSTEM.value,
                    sender_id=None,
                    message_type=MessageType.CHAT.value,
                    content=_format_stop_notice(
                        decision.reason,
                        max_hops=effective_max_hops,
                    ),
                    metadata_json={
                        "system_notice": "agent_chat_stopped",
                        "reason": decision.reason,
                        "correlation_id": source_run.correlation_id,
                        "source_run_id": source_run.id,
                    },
                )
            )
            await session.flush()
        return []

    target_agent_ids: list[str] = []
    trigger_type = RunTriggerType.AGENT_MENTION
    routing_reason = decision.reason

    if decision.route == "direct_mention":
        target_agent_ids = list(decision.target_agent_ids)
    elif decision.route == "consult_director":
        project = await session.get(Project, source_run.project_id)
        director_gw, director_model, director_headers = await resolve_director_gateway(
            session,
            project=project,
            secret_vault=secret_vault,
            fallback_gateway=fallback_gateway,
            fallback_model_id=fallback_model_id or source_agent.model_id,
            fallback_headers=fallback_headers,
        )
        if director_gw is None or not director_model:
            return []

        recent_msgs = list(
            (
                await session.execute(
                    select(Message)
                    .where(
                        Message.conversation_id == conv.id,
                        Message.sender_type != MessageSenderType.SYSTEM.value,
                    )
                    .order_by(Message.created_at.desc())
                    .limit(settings.turn_director_history_window)
                )
            )
            .scalars()
            .all()
        )
        recent_msgs.reverse()

        history: list[DirectorHistoryItem] = []
        for m in recent_msgs:
            if m.sender_type == MessageSenderType.USER.value:
                speaker = "usuario"
            elif m.sender_id and m.sender_id in agents_by_id:
                speaker = f"@{agents_by_id[m.sender_id].slug}"
            else:
                speaker = "agente"
            history.append(DirectorHistoryItem(speaker=speaker, content=m.content))

        candidates = [
            DirectorCandidate(
                id=agents_by_id[aid].id,
                slug=agents_by_id[aid].slug,
                name=agents_by_id[aid].name,
                description=agents_by_id[aid].description,
            )
            for aid in decision.candidate_agent_ids
            if aid in agents_by_id
        ]

        director_decision = await select_next_speaker(
            gateway=director_gw,
            model_id=director_model,
            candidates=candidates,
            last_speaker_slug=source_agent.slug,
            history=history,
            current_hop=source_run.depth + 1,
            max_hops=effective_max_hops,
            timeout_seconds=settings.turn_director_timeout_seconds,
            extra_headers=director_headers,
            max_tokens=settings.turn_director_max_output_tokens,
        )

        if not director_decision.should_continue or not director_decision.next_agent_id:
            session.add(
                ExecutionEvent(
                    project_id=source_run.project_id,
                    run_id=source_run.id,
                    event_type=(
                        "turn_director_fallback"
                        if director_decision.used_fallback
                        else "turn_director_stopped"
                    ),
                    payload_json={
                        "reason": director_decision.reason,
                        "conversation_state": director_decision.conversation_state,
                        "director_model_id": director_model,
                        "source_depth": source_run.depth,
                    },
                )
            )
            await session.flush()
            return []

        target_agent_ids = [director_decision.next_agent_id]
        trigger_type = RunTriggerType.AGENT_DIRECTOR
        routing_reason = director_decision.reason

    enqueued_ids: list[str] = []
    for target_agent_id in target_agent_ids:
        target = agents_by_id.get(target_agent_id)
        if target is None or not target.is_enabled:
            continue
        child_run = AgentRun(
            project_id=source_run.project_id,
            agent_id=target.id,
            conversation_id=conv.id,
            parent_run_id=source_run.id,
            correlation_id=source_run.correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=trigger_type.value,
            depth=source_run.depth + 1,
            input_json={
                "message_id": message.id,
                "from_agent_id": source_agent.id,
                "from_agent_slug": source_agent.slug,
                "routing_reason": routing_reason,
                "handoff_hop": source_run.depth + 1,
            },
        )
        session.add(child_run)
        await session.flush()
        session.add(
            ExecutionEvent(
                project_id=source_run.project_id,
                run_id=source_run.id,
                event_type="agent_handoff_enqueued",
                payload_json={
                    "child_run_id": child_run.id,
                    "from_agent_slug": source_agent.slug,
                    "target_agent_slug": target.slug,
                    "trigger_type": trigger_type.value,
                    "routing_reason": routing_reason,
                    "depth": child_run.depth,
                    "remaining_hops": decision.remaining_hops,
                    "ignored_mentions": decision.ignored_mentions,
                },
            )
        )
        session.add(
            ExecutionEvent(
                project_id=source_run.project_id,
                run_id=child_run.id,
                event_type="run_queued",
                payload_json={
                    "message_id": message.id,
                    "agent_slug": target.slug,
                    "trigger_type": trigger_type.value,
                    "from_agent_slug": source_agent.slug,
                },
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})
        enqueued_ids.append(child_run.id)

    return enqueued_ids
