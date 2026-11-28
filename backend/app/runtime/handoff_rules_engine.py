from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import canonical_args_sha256, generate_uuidv7
from app.domain.enums import (
    ApprovalStatus,
    HandoffConditionType,
    RiskLevel,
    RunStatus,
    RunTriggerType,
    ToolExecutionStatus,
    WorktreeStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    AgentWorktree,
    Approval,
    Conversation,
    ExecutionEvent,
    HandoffRule,
    Message,
    ToolExecution,
)
from app.infrastructure.notifications.push import notify_project_owner_push
from app.infrastructure.queue.postgres_queue import enqueue_job

logger = logging.getLogger(__name__)

_APPROVED_KEYWORDS = ("aprobado", "approved", "lgtm", "listo para qa", "ok para pasar")


async def _rule_matches(
    session: AsyncSession,
    *,
    rule: HandoffRule,
    source_agent: AgentProfile,
    message: Message,
) -> bool:
    ctype = rule.condition_type
    text_lower = (message.content or "").lower()
    if ctype == HandoffConditionType.ALWAYS.value:
        return True
    if ctype == HandoffConditionType.KEYWORD_MATCH.value:
        needle = (rule.condition_value or "").strip().lower()
        return bool(needle and needle in text_lower)
    if ctype == HandoffConditionType.APPROVED.value:
        custom = (rule.condition_value or "").strip().lower()
        if custom:
            return custom in text_lower
        return any(kw in text_lower for kw in _APPROVED_KEYWORDS)
    if ctype == HandoffConditionType.ON_CHANGES.value:
        wt = (
            await session.execute(
                select(AgentWorktree)
                .where(
                    AgentWorktree.project_id == rule.project_id,
                    AgentWorktree.agent_id == source_agent.id,
                    AgentWorktree.status == WorktreeStatus.ACTIVE.value,
                )
                .order_by(AgentWorktree.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return bool(wt and (wt.files_changed_json or wt.change_summary))
    return False


async def evaluate_declarative_handoff_rules(
    session: AsyncSession,
    *,
    source_run: AgentRun,
    source_agent: AgentProfile,
    message: Message,
    conv: Conversation,
    settings: Settings,
) -> list[str]:
    """Evalúa reglas declarativas de handoff configuradas para el proyecto o sala.

    Si no existen reglas activas, retorna lista vacía sin alterar el flujo normal.
    """
    max_hops = min(
        max(conv.max_agent_hops or settings.default_max_agent_hops, 2),
        settings.max_agent_hops_hard_limit,
    )
    if source_run.depth >= max_hops:
        return []

    rules = (
        await session.execute(
            select(HandoffRule)
            .where(
                HandoffRule.project_id == source_run.project_id,
                HandoffRule.source_agent_id == source_agent.id,
                HandoffRule.is_enabled.is_(True),
                or_(
                    HandoffRule.conversation_id == conv.id,
                    HandoffRule.conversation_id.is_(None),
                ),
            )
            .order_by(HandoffRule.priority.asc(), HandoffRule.created_at.asc())
        )
    ).scalars().all()
    if not rules:
        return []

    enqueued_run_ids: list[str] = []
    for rule in rules:
        if not await _rule_matches(
            session, rule=rule, source_agent=source_agent, message=message
        ):
            continue

        target_agent = await session.get(AgentProfile, rule.target_agent_id)
        if target_agent is None or not target_agent.is_enabled:
            continue

        if rule.requires_approval:
            args_payload = {
                "rule_id": rule.id,
                "rule_name": rule.name,
                "conversation_id": conv.id,
                "source_agent_slug": source_agent.slug,
                "target_agent_id": target_agent.id,
                "target_agent_slug": target_agent.slug,
                "message_id": message.id,
                "prompt_template": rule.prompt_template,
                "correlation_id": source_run.correlation_id,
                "next_depth": source_run.depth + 1,
            }
            exec_row = ToolExecution(
                project_id=source_run.project_id,
                run_id=source_run.id,
                agent_id=source_agent.id,
                tool_name="handoff_rule",
                action_name=rule.name[:120],
                idempotency_key=f"handoff_rule:{source_run.id}:{rule.id}",
                risk_level=RiskLevel.HIGH.value,
                status=ToolExecutionStatus.PENDING_APPROVAL.value,
                redacted_args_json=args_payload,
            )
            session.add(exec_row)
            await session.flush()

            appr = Approval(
                project_id=source_run.project_id,
                run_id=source_run.id,
                tool_execution_id=exec_row.id,
                agent_id=source_agent.id,
                tool_name="handoff_rule",
                action_name=rule.name[:120],
                risk_level=RiskLevel.HIGH.value,
                args_sha256=canonical_args_sha256("handoff_rule", rule.name, args_payload),
                redacted_args_json=args_payload,
                status=ApprovalStatus.PENDING.value,
                expires_at=utcnow() + timedelta(seconds=settings.approval_ttl_seconds),
            )
            session.add(appr)
            await session.flush()
            session.add(
                ExecutionEvent(
                    project_id=source_run.project_id,
                    run_id=source_run.id,
                    event_type="approval_requested",
                    payload_json={
                        "approval_id": appr.id,
                        "tool": f"handoff_rule.{rule.name}",
                        "target_agent_slug": target_agent.slug,
                    },
                )
            )
            await notify_project_owner_push(
                session,
                project_id=source_run.project_id,
                title=f"Handoff pendiente: @{source_agent.slug} → @{target_agent.slug}",
                body=f"Regla '{rule.name}' espera tu aprobación para continuar.",
                data={
                    "type": "approval",
                    "project_id": source_run.project_id,
                    "approval_id": appr.id,
                },
            )
            break

        child_run = AgentRun(
            id=generate_uuidv7(),
            project_id=source_run.project_id,
            agent_id=target_agent.id,
            conversation_id=conv.id,
            parent_run_id=source_run.id,
            correlation_id=source_run.correlation_id,
            status=RunStatus.QUEUED.value,
            trigger_type=RunTriggerType.AGENT_MENTION.value,
            depth=source_run.depth + 1,
            input_json={
                "message_id": message.id,
                "from_agent_id": source_agent.id,
                "from_agent_slug": source_agent.slug,
                "handoff_rule_id": rule.id,
                "handoff_rule_name": rule.name,
                "handoff_instruction": rule.prompt_template,
                "routing_reason": f"handoff_rule:{rule.name}",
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
                    "target_agent_slug": target_agent.slug,
                    "rule_name": rule.name,
                },
            )
        )
        await enqueue_job(session, job_type="execute_run", payload={"run_id": child_run.id})
        enqueued_run_ids.append(child_run.id)
        # Solo dispara la regla de mayor prioridad que coincida por turno
        break

    return enqueued_run_ids
