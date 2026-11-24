from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentRun, ExecutionEvent, JobQueueItem


def _is_postgres(session: AsyncSession) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


async def notify_channel(session: AsyncSession, channel: str, payload: str) -> None:
    """Emite pg_notify cuando el motor es PostgreSQL; no-op seguro en SQLite de tests."""
    if _is_postgres(session):
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": channel, "payload": payload},
        )


async def enqueue_job(
    session: AsyncSession,
    *,
    job_type: str,
    payload: dict[str, Any],
    max_attempts: int = 3,
    delay_seconds: int = 0,
) -> JobQueueItem:
    """Encola un trabajo dentro de la transacción activa del llamador."""
    job = JobQueueItem(
        job_type=job_type,
        payload_json=payload,
        status=JobStatus.PENDING.value,
        max_attempts=max_attempts,
        run_after=utcnow() + timedelta(seconds=delay_seconds),
    )
    session.add(job)
    await session.flush()
    await notify_channel(session, "ade_jobs", job.id)
    return job


async def claim_next_job(
    session: AsyncSession,
    *,
    worker_id: str,
    lease_seconds: int = 45,
) -> JobQueueItem | None:
    """Reclama atómicamente el siguiente trabajo pendiente (SKIP LOCKED en PostgreSQL)."""
    now = utcnow()
    stmt = (
        select(JobQueueItem)
        .where(
            JobQueueItem.status == JobStatus.PENDING.value,
            JobQueueItem.run_after <= now,
        )
        .order_by(JobQueueItem.run_after.asc(), JobQueueItem.id.asc())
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
        backoff_seconds = 2 ** job.attempts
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
