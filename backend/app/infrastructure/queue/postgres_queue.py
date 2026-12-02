from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentProfile, AgentRun, ExecutionEvent, JobQueueItem
from app.infrastructure.realtime.bus import get_realtime_bus


def _is_postgres(session: AsyncSession) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _session_db_url(session: AsyncSession) -> str:
    bind = session.get_bind()
    if bind is None:
        return ""
    url = getattr(bind, "url", None)
    return str(url) if url is not None else ""


async def has_pending_compaction_job(
    session: AsyncSession,
    *,
    conversation_id: str,
) -> bool:
    """Evita duplicar jobs de compactación en background para la misma conversación."""
    rows = (
        (
            await session.execute(
                select(JobQueueItem.payload_json).where(
                    JobQueueItem.job_type == "compact_conversation",
                    JobQueueItem.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)),
                )
            )
        )
        .scalars()
        .all()
    )
    return any(isinstance(p, dict) and p.get("conversation_id") == conversation_id for p in rows)


async def notify_jobs_wakeup(
    session: AsyncSession,
    payload: dict[str, Any] | None = None,
) -> None:
    """Despierta al worker (PG NOTIFY o pub/sub local) cuando hay trabajo listo."""
    notify_payload = payload or {"event": "wakeup"}
    if _is_postgres(session):
        await session.execute(
            text("SELECT pg_notify('ade_jobs', :payload)"),
            {"payload": json.dumps(notify_payload, separators=(",", ":"))},
        )
    else:
        db_url = _session_db_url(session)
        if db_url:
            get_realtime_bus(db_url)._publish_local("ade_jobs", notify_payload)


async def enqueue_job(
    session: AsyncSession,
    *,
    job_type: str,
    payload: dict[str, Any],
    max_attempts: int = 3,
    delay_seconds: int = 0,
    agent_id: str | None = None,
    priority: int = 100,
) -> JobQueueItem:
    """Encola un trabajo dentro de la transacción activa y notifica al worker al instante."""
    resolved_agent_id = agent_id
    if (
        resolved_agent_id is None
        and job_type in ("execute_run", "resume_run")
        and payload.get("run_id")
    ):
        run = await session.get(AgentRun, str(payload["run_id"]))
        if run is not None:
            resolved_agent_id = run.agent_id

    job = JobQueueItem(
        job_type=job_type,
        agent_id=resolved_agent_id,
        priority=priority,
        payload_json=payload,
        status=JobStatus.PENDING.value,
        max_attempts=max_attempts,
        run_after=utcnow() + timedelta(seconds=delay_seconds),
    )
    session.add(job)
    await session.flush()

    await notify_jobs_wakeup(session, {"job_id": job.id, "job_type": job_type})
    return job


async def claim_next_job(
    session: AsyncSession,
    *,
    worker_id: str,
    lease_seconds: int = 45,
) -> JobQueueItem | None:
    """Reclama atómicamente el siguiente job pendiente respetando prioridad y pausa por agente."""
    now = utcnow()
    paused_agents_subq = select(AgentProfile.id).where(AgentProfile.queue_paused.is_(True))
    stmt = (
        select(JobQueueItem)
        .where(
            JobQueueItem.status == JobStatus.PENDING.value,
            JobQueueItem.run_after <= now,
            or_(
                JobQueueItem.agent_id.is_(None),
                JobQueueItem.agent_id.notin_(paused_agents_subq),
            ),
        )
        .order_by(
            JobQueueItem.priority.asc(),
            JobQueueItem.run_after.asc(),
            JobQueueItem.id.asc(),
        )
        .limit(1)
    )
    if _is_postgres(session):
        stmt = stmt.with_for_update(skip_locked=True)

    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        return None

    job.status = JobStatus.RUNNING.value
    job.worker_id = worker_id
    job.attempts += 1
    job.locked_until = now + timedelta(seconds=lease_seconds)
    await session.commit()
    await session.refresh(job)
    return job


async def heartbeat_job(
    session: AsyncSession,
    *,
    job_id: str,
    worker_id: str,
    lease_seconds: int = 45,
) -> bool:
    job = await session.get(JobQueueItem, job_id)
    if not job or job.status != JobStatus.RUNNING.value or job.worker_id != worker_id:
        return False
    job.locked_until = utcnow() + timedelta(seconds=lease_seconds)
    await session.commit()
    return True


async def complete_job(session: AsyncSession, job_id: str) -> None:
    job = await session.get(JobQueueItem, job_id)
    if not job:
        return
    job.status = JobStatus.COMPLETED.value
    job.locked_until = None
    await session.commit()


async def fail_job(session: AsyncSession, job_id: str, error_message: str) -> JobStatus:
    job = await session.get(JobQueueItem, job_id)
    if not job:
        return JobStatus.DEAD
    job.last_error = error_message[:2000]
    job.locked_until = None
    if job.attempts < job.max_attempts:
        backoff_seconds = 2**job.attempts
        job.status = JobStatus.PENDING.value
        job.run_after = utcnow() + timedelta(seconds=backoff_seconds)
        await session.commit()
        return JobStatus.PENDING
    job.status = JobStatus.DEAD.value
    await session.commit()
    return JobStatus.DEAD


async def reconcile_orphaned_jobs(session: AsyncSession) -> int:
    """Detecta leases vencidos tras caída de un worker y recupera estado coherente."""
    now = utcnow()
    stmt = select(JobQueueItem).where(
        JobQueueItem.status == JobStatus.RUNNING.value,
        JobQueueItem.locked_until.is_not(None),
        JobQueueItem.locked_until < now,
    )
    expired_jobs = (await session.execute(stmt)).scalars().all()
    reconciled = 0

    for job in expired_jobs:
        reconciled += 1
        job.locked_until = None
        job.worker_id = None
        job.last_error = "Lease expirado: el worker anterior se detuvo inesperadamente"
        if job.attempts < job.max_attempts:
            job.status = JobStatus.PENDING.value
            job.run_after = now
            # El reintento pasa por `execute_run`, que no reanuda un RUNNING que ya nadie
            # ejecuta: sin volverlo a QUEUED el run quedaría colgado para siempre.
            run_id = job.payload_json.get("run_id")
            if run_id:
                run = await session.get(AgentRun, run_id)
                if run and run.status == RunStatus.RUNNING.value:
                    run.status = RunStatus.QUEUED.value
        else:
            job.status = JobStatus.DEAD.value
            run_id = job.payload_json.get("run_id")
            if run_id:
                run = await session.get(AgentRun, run_id)
                if run and run.status == RunStatus.RUNNING.value:
                    run.status = RunStatus.FAILED.value
                    run.error_message = "Ejecución interrumpida por caída del worker"
                    run.finished_at = now
                    session.add(
                        ExecutionEvent(
                            project_id=run.project_id,
                            run_id=run.id,
                            event_type="run_failed",
                            payload_json={"reason": "worker_lease_expired"},
                        )
                    )

    if reconciled:
        await session.commit()
    return reconciled
