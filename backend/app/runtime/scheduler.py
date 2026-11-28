from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import RunStatus, RunTriggerType
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Conversation,
    ConversationParticipant,
    ExecutionEvent,
    Routine,
    RoutineExecution,
)
from app.infrastructure.queue.postgres_queue import enqueue_job


async def _resolve_routine_conversation_id(
    session: AsyncSession, routine: Routine
) -> str | None:
    """Devuelve la conversación destino de la rutina; si no tiene, usa o crea el chat 1:1 del agente."""
    if routine.conversation_id:
        return routine.conversation_id

    existing_conv_id = (
        await session.execute(
            select(Conversation.id)
            .join(
                ConversationParticipant,
                ConversationParticipant.conversation_id == Conversation.id,
            )
            .where(
                Conversation.project_id == routine.project_id,
                Conversation.type == "direct",
                ConversationParticipant.participant_type == "agent",
                ConversationParticipant.participant_id == routine.agent_id,
            )
            .order_by(Conversation.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing_conv_id:
        routine.conversation_id = existing_conv_id
        return existing_conv_id

    agent = await session.get(AgentProfile, routine.agent_id)
    conv = Conversation(
        project_id=routine.project_id,
        type="direct",
        title=f"Chat con {agent.name if agent else 'bot'}",
    )
    session.add(conv)
    await session.flush()
    session.add(
        ConversationParticipant(
            conversation_id=conv.id,
            participant_type="agent",
            participant_id=routine.agent_id,
        )
    )
    await session.flush()
    routine.conversation_id = conv.id
    return conv.id


async def trigger_routine(
    session: AsyncSession, routine: Routine
) -> tuple[AgentRun, RoutineExecution]:
    """Crea el AgentRun y RoutineExecution de una rutina y programa la siguiente corrida."""
    now = utcnow()
    target_conv_id = await _resolve_routine_conversation_id(session, routine)
    run = AgentRun(
        project_id=routine.project_id,
        agent_id=routine.agent_id,
        conversation_id=target_conv_id,
        status=RunStatus.QUEUED.value,
        trigger_type=RunTriggerType.SCHEDULED_ROUTINE.value,
        input_json={
            "routine_id": routine.id,
            "routine_name": routine.name,
            "instruction": routine.instruction,
        },
    )
    session.add(run)
    await session.flush()

    re = RoutineExecution(
        routine_id=routine.id,
        run_id=run.id,
        status="queued",
        started_at=now,
    )
    session.add(re)
    session.add(
        ExecutionEvent(
            project_id=routine.project_id,
            run_id=run.id,
            event_type="run_queued",
            payload_json={"routine_id": routine.id, "routine_name": routine.name},
        )
    )

    routine.last_run_at = now
    routine.next_run_at = now + timedelta(minutes=max(routine.interval_minutes, 1))
    await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
    await session.flush()
    return run, re


async def tick_due_routines(session: AsyncSession) -> int:
    """Dispara todas las rutinas activas vencidas (next_run_at <= now)."""
    now = utcnow()
    stmt = (
        select(Routine)
        .where(Routine.is_enabled.is_(True), Routine.next_run_at <= now)
        .order_by(Routine.next_run_at.asc())
        .limit(20)
    )
    due = (await session.execute(stmt)).scalars().all()
    for routine in due:
        await trigger_routine(session, routine)
    if due:
        await session.commit()
    return len(due)


async def finalize_routine_execution(session: AsyncSession, run: AgentRun) -> None:
    """Actualiza estado de RoutineExecution y auto-pausa la rutina tras fallos consecutivos."""
    if run.trigger_type != RunTriggerType.SCHEDULED_ROUTINE.value:
        return
    routine_id = (run.input_json or {}).get("routine_id")
    if not routine_id:
        return
    routine = await session.get(Routine, routine_id)
    re = (
        await session.execute(
            select(RoutineExecution)
            .where(RoutineExecution.run_id == run.id)
            .order_by(RoutineExecution.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    now = utcnow()
    if re is not None:
        re.status = run.status
        re.error_message = run.error_message
        re.finished_at = now

    if routine is not None:
        routine.last_status = run.status
        if run.status == RunStatus.COMPLETED.value:
            routine.consecutive_failures = 0
        elif run.status == RunStatus.FAILED.value:
            routine.consecutive_failures += 1
            if routine.consecutive_failures >= routine.max_consecutive_failures:
                routine.is_enabled = False
