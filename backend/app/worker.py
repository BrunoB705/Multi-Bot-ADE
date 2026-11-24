from __future__ import annotations

import asyncio
import os
import signal
import socket
import sys

import structlog

from app.core.config import Settings, get_settings
from app.core.security import SecretVault
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.queue.postgres_queue import (
    claim_next_job,
    complete_job,
    fail_job,
    reconcile_orphaned_jobs,
)
from app.runtime.runner import AgentRuntime
from app.runtime.scheduler import tick_due_routines

logger = structlog.get_logger("mb_ade.worker")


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
            await fail_job(session, job.id, str(exc))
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
