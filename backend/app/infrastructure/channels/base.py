from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault, generate_uuidv7
from app.domain.enums import (
    ACP_PROVIDER_TYPES,
    ApprovalStatus,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunStatus,
    RunTriggerType,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Approval,
    ChannelBinding,
    ChannelBridgeConfig,
    Conversation,
    ConversationParticipant,
    ExecutionEvent,
    Message,
    User,
)
from app.infrastructure.queue.postgres_queue import enqueue_job
from app.orchestration.policies import ParticipantAgentInfo
from app.runtime.entry_router import route_user_message

TELEGRAM_MAX_LEN = 4096
DISCORD_MAX_LEN = 2000


def is_external_user_allowed(external_user_id: str, allowed_ids: Sequence[str]) -> bool:
    """Allowlist fail-closed: devuelve False si está vacía o el usuario no coincide."""
    clean_uid = str(external_user_id or "").strip()
    if not clean_uid:
        return False
    allowed = {str(uid).strip() for uid in allowed_ids if str(uid).strip()}
    if not allowed:
        return False
    return clean_uid in allowed


def chunk_text_for_platform(text: str, *, max_len: int) -> list[str]:
    """Divide texto largo respetando saltos de línea/espacios para límites de Telegram/Discord."""
    raw = (text or "").strip()
    if not raw:
        return []
    if max_len <= 0 or len(raw) <= max_len:
        return [raw]
    chunks: list[str] = []
    remaining = raw
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        slice_part = remaining[:max_len]
        split_at = slice_part.rfind("\n")
        if split_at < max_len // 3:
            split_at = slice_part.rfind(" ")
        if split_at < max_len // 3:
            split_at = max_len
        chunk = remaining[:split_at].rstrip()
        if not chunk:
            chunk = remaining[:max_len]
            split_at = max_len
        chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()
    return chunks


def parse_approval_callback(data: str) -> tuple[ApprovalStatus, str] | None:
    """Parsea `appr:approve:<id>` o `appr:reject:<id>`."""
    raw = (data or "").strip()
    if raw.startswith("appr:approve:"):
        aid = raw[len("appr:approve:") :].strip()
        return (ApprovalStatus.APPROVED, aid) if aid else None
    if raw.startswith("appr:reject:"):
        aid = raw[len("appr:reject:") :].strip()
        return (ApprovalStatus.REJECTED, aid) if aid else None
    return None


async def resolve_target_conversation(
    session: AsyncSession,
    *,
    platform: str,
    external_chat_id: str,
    default_project_id: str | None,
    default_conversation_id: str | None,
) -> tuple[str, str] | None:
    """Resuelve `(project_id, conversation_id)` desde `ChannelBinding` o los defaults del puente."""
    binding = (
        await session.execute(
            select(ChannelBinding).where(
                ChannelBinding.platform == platform,
                ChannelBinding.external_chat_id == str(external_chat_id),
            )
        )
    ).scalar_one_or_none()
    if binding is not None:
        return binding.project_id, binding.conversation_id

    if default_project_id and default_conversation_id:
        conv = await session.get(Conversation, default_conversation_id)
        if conv is not None and conv.project_id == default_project_id:
            return default_project_id, default_conversation_id

    if default_project_id:
        conv = (
            await session.execute(
                select(Conversation)
                .where(Conversation.project_id == default_project_id)
                .order_by(Conversation.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if conv is not None:
            return default_project_id, conv.id

    bridge = (
        await session.execute(
            select(ChannelBridgeConfig).where(ChannelBridgeConfig.platform == platform)
        )
    ).scalar_one_or_none()
    if bridge and bridge.default_project_id and bridge.default_conversation_id:
        return bridge.default_project_id, bridge.default_conversation_id
    return None


async def dispatch_external_user_message(
    session: AsyncSession,
    *,
    project_id: str,
    conversation_id: str,
    content: str,
    platform: str,
    external_user_id: str,
    external_chat_id: str,
    external_message_id: str | None = None,
    settings: Settings | None = None,
    secret_vault: SecretVault | None = None,
) -> tuple[Message, list[AgentRun]]:
    """Persiste un mensaje recibido desde Telegram/Discord y encola las corridas de agentes."""
    conv = await session.get(Conversation, conversation_id)
    if conv is None or conv.project_id != project_id:
        raise ValueError("La sala configurada para este canal ya no existe.")

    owner = (
        await session.execute(select(User).order_by(User.created_at.asc()).limit(1))
    ).scalar_one_or_none()

    part_rows = (
        (
            await session.execute(
                select(ConversationParticipant.participant_id)
                .where(
                    ConversationParticipant.conversation_id == conversation_id,
                    ConversationParticipant.participant_type == ParticipantType.AGENT.value,
                )
                .order_by(ConversationParticipant.id.asc())
            )
        )
        .scalars()
        .all()
    )
    participant_agents: list[ParticipantAgentInfo] = []
    agents_by_id: dict[str, AgentProfile] = {}
    if part_rows:
        db_agents = (
            (await session.execute(select(AgentProfile).where(AgentProfile.id.in_(part_rows))))
            .scalars()
            .all()
        )
        agents_by_id = {a.id: a for a in db_agents}
        for aid in part_rows:
            ag = agents_by_id.get(aid)
            if ag is not None:
                participant_agents.append(
                    ParticipantAgentInfo(id=ag.id, slug=ag.slug, is_enabled=ag.is_enabled)
                )

    clean_text = content.strip()
    if settings is not None:
        routing = await route_user_message(
            session,
            conv=conv,
            content=clean_text,
            reply_to_message_id=None,
            participants=participant_agents,
            agents_by_id=agents_by_id,
            settings=settings,
            secret_vault=secret_vault,
        )
        target_ids = routing.target_agent_ids
        trigger_type = routing.trigger_type.value
        routing_reason = routing.routing_reason
        mentioned_slugs = routing.mentioned_slugs
        ignored_mentions = routing.ignored_mentions
    else:
        enabled_ids = [p.id for p in participant_agents if p.is_enabled]
        target_ids = enabled_ids[:1]
        trigger_type = RunTriggerType.USER_MESSAGE.value
        routing_reason = "bridge_default"
        mentioned_slugs = []
        ignored_mentions = []

    next_seq = (
        int(
            (
                await session.execute(
                    select(func.coalesce(func.max(Message.sequence), 0)).where(
                        Message.conversation_id == conversation_id
                    )
                )
            ).scalar_one()
        )
        + 1
    )
    turn_correlation_id = generate_uuidv7()
    msg = Message(
        conversation_id=conversation_id,
        sequence=next_seq,
        sender_type=MessageSenderType.USER.value,
        sender_id=owner.id if owner else None,
        message_type=MessageType.CHAT.value,
        content=clean_text,
        metadata_json={
            "correlation_id": turn_correlation_id,
            "routing_reason": routing_reason,
            "mentioned_slugs": mentioned_slugs,
            "ignored_mentions": ignored_mentions,
            "channel_bridge": {
                "platform": platform,
                "external_user_id": str(external_user_id),
                "external_chat_id": str(external_chat_id),
                "external_message_id": external_message_id,
            },
        },
    )
    session.add(msg)
    conv.updated_at = utcnow()
    await session.flush()

    valid_targets = [
        agents_by_id[tid]
        for tid in target_ids
        if tid in agents_by_id and agents_by_id[tid].is_enabled
    ]
    planned_runs: list[tuple[AgentProfile, str]] = [(ag, generate_uuidv7()) for ag in valid_targets]
    created_runs: list[AgentRun] = []
    for agent, planned_id in planned_runs:
        sibling_ids = [rid for other_ag, rid in planned_runs if other_ag.id != agent.id]
        sibling_slugs = [other_ag.slug for other_ag, _ in planned_runs if other_ag.id != agent.id]
        run = AgentRun(
            id=planned_id,
            project_id=project_id,
            agent_id=agent.id,
            conversation_id=conversation_id,
            correlation_id=turn_correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=trigger_type,
            input_json={
                "message_id": msg.id,
                "routing_reason": routing_reason,
                "sibling_run_ids": sibling_ids,
                "sibling_agent_slugs": sibling_slugs,
                "channel_bridge_platform": platform,
            },
        )
        session.add(run)
        await session.flush()
        session.add(
            ExecutionEvent(
                project_id=project_id,
                run_id=run.id,
                event_type="run_queued",
                payload_json={
                    "message_id": msg.id,
                    "agent_slug": agent.slug,
                    "trigger_type": trigger_type,
                },
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
        created_runs.append(run)

    await session.commit()
    return msg, created_runs


async def resolve_external_approval(
    session: AsyncSession,
    *,
    approval_id: str,
    decision: ApprovalStatus,
    note: str = "",
) -> tuple[bool, str]:
    """Resuelve una `Approval` pendiente desde Telegram/Discord y re-encola el run si aplica."""
    appr = await session.get(Approval, approval_id)
    if appr is None:
        return False, "Aprobación no encontrada."
    if appr.status != ApprovalStatus.PENDING.value:
        return False, f"Esta aprobación ya fue resuelta ({appr.status})."

    expires_at = appr.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if utcnow() >= expires_at:
            appr.status = ApprovalStatus.EXPIRED.value
            await session.commit()
            return False, "La aprobación expiró."

    owner = (
        await session.execute(select(User).order_by(User.created_at.asc()).limit(1))
    ).scalar_one_or_none()

    appr.status = decision.value
    appr.decision_note = note or None
    appr.decided_by_user_id = owner.id if owner else None
    appr.decided_at = utcnow()

    run = await session.get(AgentRun, appr.run_id)
    if appr.tool_name == "workflow_approval":
        args = appr.redacted_args_json or {}
        wf_run_id = args.get("workflow_run_id")
        wf_node_id = args.get("node_id")
        if isinstance(wf_run_id, str) and isinstance(wf_node_id, str):
            from app.runtime.workflow_engine import resolve_workflow_approval

            await resolve_workflow_approval(
                session,
                workflow_run_id=wf_run_id,
                node_id=wf_node_id,
                approved=decision == ApprovalStatus.APPROVED,
                note=note,
                sync_approval=False,
                decided_by_user_id=appr.decided_by_user_id,
            )
    elif appr.tool_name == "handoff_rule" and decision == ApprovalStatus.APPROVED:
        args = appr.redacted_args_json or {}
        target_agent_id = args.get("target_agent_id")
        conv_id = args.get("conversation_id")
        if isinstance(target_agent_id, str) and isinstance(conv_id, str):
            child_run = AgentRun(
                id=generate_uuidv7(),
                project_id=appr.project_id,
                agent_id=target_agent_id,
                conversation_id=conv_id,
                parent_run_id=appr.run_id,
                correlation_id=str(args.get("correlation_id") or appr.run_id),
                status=RunStatus.QUEUED.value,
                trigger_type=RunTriggerType.AGENT_MENTION.value,
                depth=int(args.get("next_depth") or 1),
                input_json={
                    "message_id": args.get("message_id"),
                    "from_agent_slug": args.get("source_agent_slug"),
                    "handoff_rule_id": args.get("rule_id"),
                    "handoff_rule_name": args.get("rule_name"),
                    "handoff_instruction": args.get("prompt_template") or "",
                    "routing_reason": f"handoff_rule_approved:{args.get('rule_name', '')}",
                },
            )
            session.add(child_run)
            await session.flush()
            await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})
    elif appr.tool_name in ACP_PROVIDER_TYPES:
        session.add(
            ExecutionEvent(
                project_id=appr.project_id,
                run_id=appr.run_id,
                event_type="approval_decided",
                payload_json={"approval_id": appr.id, "decision": appr.status, "inline": True},
            )
        )
    elif run is not None and run.status == RunStatus.AWAITING_APPROVAL.value:
        run.status = RunStatus.QUEUED.value
        session.add(
            ExecutionEvent(
                project_id=appr.project_id,
                run_id=run.id,
                event_type="approval_decided",
                payload_json={"approval_id": appr.id, "decision": appr.status},
            )
        )
        await enqueue_job(session, job_type="resume_run", payload={"run_id": run.id})

    await session.commit()
    verb = (
        "✅ Aprobación aceptada"
        if decision == ApprovalStatus.APPROVED
        else "❌ Aprobación rechazada"
    )
    return True, f"{verb} ({appr.tool_name}.{appr.action_name})."


async def build_status_summary(session: AsyncSession, *, project_id: str) -> str:
    """Resumen compacto de bots del proyecto y aprobaciones pendientes."""
    agents = (
        (
            await session.execute(
                select(AgentProfile)
                .where(AgentProfile.project_id == project_id)
                .order_by(AgentProfile.slug.asc())
            )
        )
        .scalars()
        .all()
    )
    pending = (
        (
            await session.execute(
                select(Approval)
                .where(
                    Approval.project_id == project_id,
                    Approval.status == ApprovalStatus.PENDING.value,
                )
                .order_by(Approval.created_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    lines = [
        f"🤖 Bots ({len(agents)}): "
        + (", ".join(f"@{a.slug}" for a in agents) if agents else "ninguno"),
        f"🛡️ Aprobaciones pendientes: {len(pending)}",
    ]
    for ap in pending:
        lines.append(f"• [{ap.id[:8]}] {ap.tool_name}.{ap.action_name} ({ap.risk_level})")
    return "\n".join(lines)
