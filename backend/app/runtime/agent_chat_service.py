from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    ConversationChatMode,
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


async def count_agent_replies_in_correlation(
    session: AsyncSession,
    *,
    correlation_id: str,
) -> int:
    """Cuenta cuántos intercambios agente→agente ya ocurrieron para un mismo turno del usuario."""
    rows = (
        await session.execute(
            select(AgentRun.id).where(
                AgentRun.correlation_id == correlation_id,
                AgentRun.trigger_type.in_(
                    (
                        RunTriggerType.AGENT_REPLY.value,
                        RunTriggerType.AGENT_MENTION.value,
                    )
                ),
            )
        )
    ).scalars().all()
    return len(rows)


async def _build_provider_gateway(
    session: AsyncSession,
    *,
    project_id: str,
    provider_connection_id: str | None,
    secret_vault: SecretVault | None,
    title: str = "Multi-Bot ADE Router",
) -> tuple[ModelGateway | None, dict[str, str] | None]:
    if not provider_connection_id:
        return None, None
    provider = await session.get(ProviderConnection, provider_connection_id)
    if provider is None or provider.project_id != project_id or not provider.is_enabled:
        return None, None
    api_key: str | None = None
    if provider.credential_id and secret_vault is not None:
        cred = await session.get(SecretCredential, provider.credential_id)
        if cred is not None:
            api_key = secret_vault.decrypt(cred.encrypted_value)
    extra_headers: dict[str, str] = {}
    if provider.provider_type == "openrouter":
        extra_headers["X-Title"] = title
    if provider.provider_type == "opencode" or "opencode" in provider.name.lower():
        extra_headers["x-opencode-session"] = f"ade-router-{project_id}"
    return (
        OpenAICompatibleAdapter(
            base_url=provider.base_url,
            api_key=api_key,
            provider_name=provider.provider_type,
        ),
        extra_headers or None,
    )


async def resolve_director_gateway(
    session: AsyncSession,
    *,
    project: Project | None,
    secret_vault: SecretVault | None,
    fallback_gateway: ModelGateway | None,
    fallback_model_id: str | None,
    fallback_headers: dict[str, str] | None,
    preferred_agent: AgentProfile | None = None,
) -> tuple[ModelGateway | None, str | None, dict[str, str] | None]:
    """Resuelve el gateway y modelo rápido (prioriza director del proyecto -> talker -> agente)."""
    if (
        project is not None
        and project.turn_director_model_id
        and project.turn_director_model_id.strip()
    ):
        director_model = project.turn_director_model_id.strip()
        if project.turn_director_provider_connection_id:
            gw, headers = await _build_provider_gateway(
                session,
                project_id=project.id,
                provider_connection_id=project.turn_director_provider_connection_id,
                secret_vault=secret_vault,
                title="Multi-Bot ADE Turn Director",
            )
            if gw is not None:
                return gw, director_model, headers
        if fallback_gateway is not None:
            return fallback_gateway, director_model, fallback_headers
        if preferred_agent is not None and preferred_agent.provider_connection_id:
            gw, headers = await _build_provider_gateway(
                session,
                project_id=project.id,
                provider_connection_id=preferred_agent.provider_connection_id,
                secret_vault=secret_vault,
                title="Multi-Bot ADE Router",
            )
            if gw is not None:
                return gw, director_model, headers

    # Fallback inteligente: usar el provider del `preferred_agent` con su `talker_model_id`
    if (
        fallback_gateway is None
        and preferred_agent is not None
        and preferred_agent.provider_connection_id
    ):
        gw, headers = await _build_provider_gateway(
            session,
            project_id=preferred_agent.project_id,
            provider_connection_id=preferred_agent.provider_connection_id,
            secret_vault=secret_vault,
            title="Multi-Bot ADE Fast Helper",
        )
        if gw is not None:
            model = preferred_agent.talker_model_id or fallback_model_id or preferred_agent.model_id
            return gw, model, headers

    if (
        preferred_agent is not None
        and preferred_agent.talker_model_id
        and preferred_agent.talker_model_id.strip()
    ):
        return fallback_gateway, preferred_agent.talker_model_id.strip(), fallback_headers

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
    if conv is None:
        return []

    # 0. Reglas declarativas de handoff (si el usuario definió flujos explícitos)
    from app.runtime.handoff_rules_engine import evaluate_declarative_handoff_rules

    rule_enqueued = await evaluate_declarative_handoff_rules(
        session,
        source_run=source_run,
        source_agent=source_agent,
        message=message,
        conv=conv,
        settings=settings,
    )
    if rule_enqueued:
        return rule_enqueued

    if conv.type != ConversationType.GROUP.value or not conv.allow_agent_to_agent:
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
        # En modo `natural` (estilo OpenBot), las @menciones entre agentes respetan
        # el techo acotado por turno (`default_max_agent_replies_per_turn`).
        if conv.chat_mode == ConversationChatMode.NATURAL.value:
            used_replies = await count_agent_replies_in_correlation(
                session, correlation_id=source_run.correlation_id
            )
            if used_replies >= settings.default_max_agent_replies_per_turn:
                return []
        target_agent_ids = list(decision.target_agent_ids)
    elif decision.route == "consult_director":
        # En modo `natural` (estilo OpenBot), las respuestas ordinarias NO disparan
        # al Turn Director: silencio salvo `conversation.reply_to_agent` o @mención.
        if conv.chat_mode != ConversationChatMode.GUIDED_DEBATE.value:
            return []
        project = await session.get(Project, source_run.project_id)
        director_gw, director_model, director_headers = await resolve_director_gateway(
            session,
            project=project,
            secret_vault=secret_vault,
            fallback_gateway=fallback_gateway,
            fallback_model_id=fallback_model_id or source_agent.model_id,
            fallback_headers=fallback_headers,
            preferred_agent=source_agent,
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
