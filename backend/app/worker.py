from __future__ import annotations

import asyncio
import os
import signal
import socket
import sys

import structlog

from app.core.config import Settings, get_settings
from app.core.security import SecretVault
from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentRun, ExecutionEvent
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.queue.postgres_queue import (
    claim_next_job,
    complete_job,
    fail_job,
    heartbeat_job,
    reconcile_orphaned_jobs,
)
from app.runtime.runner import AgentRuntime
from app.runtime.scheduler import tick_due_routines

logger = structlog.get_logger("mb_ade.worker")


async def _heartbeat_loop(
    *,
    session_factory,
    job_id: str,
    worker_id: str,
    lease_seconds: int,
    interval_seconds: float,
) -> None:
    """Renueva el lease del job mientras dura la ejecución.

    Una llamada al modelo puede tardar más que el lease; sin renovación otro worker
    reencola el job y ejecuta el mismo `AgentRun` en paralelo.
    """
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with session_factory() as session:
                await heartbeat_job(
                    session,
                    job_id=job_id,
                    worker_id=worker_id,
                    lease_seconds=lease_seconds,
                )
        except Exception:
            # El heartbeat no debe tumbar el job; se registra para no tragar el fallo.
            logger.warning("job_heartbeat_failed", job_id=job_id, exc_info=True)


async def _fail_run_after_dead_job(
    *,
    session_factory,
    run_id: str,
    error_message: str,
) -> None:
    """Marca el run como FAILED cuando el job que lo ejecutaba agotó los reintentos."""
    async with session_factory() as session:
        run = await session.get(AgentRun, run_id)
        if run is None or run.status in (
            RunStatus.COMPLETED.value,
            RunStatus.FAILED.value,
            RunStatus.CANCELLED.value,
        ):
            return
        run.status = RunStatus.FAILED.value
        run.error_message = error_message[:2000]
        run.finished_at = utcnow()
        session.add(
            ExecutionEvent(
                project_id=run.project_id,
                run_id=run.id,
                event_type="run_failed",
                payload_json={"reason": "job_dead_after_retries"},
            )
        )
        await session.commit()


async def run_worker_once(
    *,
    session_factory,
    runtime: AgentRuntime,
    worker_id: str,
    lease_seconds: int = 45,
) -> bool:
    """Procesa un único job pendiente si existe; devuelve True si procesó alguno."""
    async with session_factory() as session:
        job = await claim_next_job(session, worker_id=worker_id, lease_seconds=lease_seconds)
    if job is None:
        return False

    run_id: str | None = None
    heartbeat_task = asyncio.create_task(
        _heartbeat_loop(
            session_factory=session_factory,
            job_id=job.id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            interval_seconds=max(1.0, lease_seconds / 3),
        )
    )
    try:
        if job.job_type in ("execute_run", "resume_run"):
            run_id = str(job.payload_json["run_id"])
            async with session_factory() as session:
                await runtime.execute_run(session, run_id)
        async with session_factory() as session:
            await complete_job(session, job.id)
    except Exception as exc:
        logger.error("job_failed", job_id=job.id, job_type=job.job_type, error=str(exc))
        async with session_factory() as session:
            status = await fail_job(session, job.id, str(exc))
        if status == JobStatus.DEAD and run_id is not None:
            await _fail_run_after_dead_job(
                session_factory=session_factory,
                run_id=run_id,
                error_message=str(exc),
            )
    finally:
        heartbeat_task.cancel()
        await asyncio.gather(heartbeat_task, return_exceptions=True)
    return True


async def run_worker_loop(settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    engine = create_engine_from_settings(cfg)
    await init_db_schema(engine)
    session_factory = create_session_factory(engine)
    runtime = AgentRuntime(settings=cfg, secret_vault=SecretVault(cfg.master_key))
    worker_id = f"{socket.gethostname()}-{os.getpid()}"

    stop_event = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    async with session_factory() as session:
        reconciled = await reconcile_orphaned_jobs(session)
        if reconciled:
            logger.warning("orphaned_jobs_reconciled", count=reconciled)

    logger.info("worker_started", worker_id=worker_id)
    try:
        while not stop_event.is_set():
            async with session_factory() as session:
                await tick_due_routines(session)
            processed = await run_worker_once(
                session_factory=session_factory,
                runtime=runtime,
                worker_id=worker_id,
                lease_seconds=cfg.worker_lease_seconds,
            )
            if not processed:
                await asyncio.sleep(cfg.worker_poll_interval_seconds)
    finally:
        await engine.dispose()
        logger.info("worker_stopped", worker_id=worker_id)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_worker_loop())
