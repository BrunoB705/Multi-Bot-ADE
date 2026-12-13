from __future__ import annotations

import asyncio
import os
import signal
import socket
import sys
from collections import defaultdict
from contextlib import suppress

import structlog

from app.core.config import Settings, get_settings
from app.core.security import SecretVault
from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.channels import ChannelBridgeManager
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentProfile, AgentRun, ExecutionEvent, JobQueueItem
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
from app.infrastructure.realtime.bus import get_realtime_bus
from app.runtime.coder_runtime import execute_coding_task_turn, execute_prepare_coding_task
from app.runtime.memory import consolidate_episodic_memory_for_agent, run_background_compaction
from app.runtime.runner import AgentRuntime
from app.runtime.scheduler import tick_due_routines
from app.runtime.workflow_engine import execute_workflow_run, tick_due_workflows

logger = structlog.get_logger("mb_ade.worker")


async def _heartbeat_loop(
    *,
    session_factory,
    job_id: str,
    worker_id: str,
    lease_seconds: int,
    interval_seconds: float,
) -> None:
    """Renueva el lease del job mientras dura la ejecución."""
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


async def _resolve_lane_key(session_factory, job: JobQueueItem) -> str | None:
    """Determina el lane por conversación/agente o por tarea de Modo Coder."""
    if job.job_type == "compact_conversation":
        cid = job.payload_json.get("conversation_id")
        return f"compact:{cid}" if cid else None
    if job.job_type in ("prepare_coding_task", "run_coding_task_turn"):
        tid = job.payload_json.get("task_id")
        return f"coder_task:{tid}" if tid else None
    if job.job_type in ("execute_run", "resume_run"):
        run_id = job.payload_json.get("run_id")
        if not run_id:
            return None
        async with session_factory() as session:
            run = await session.get(AgentRun, str(run_id))
            if run is None:
                return None
            return f"lane:{run.conversation_id or 'global'}:{run.agent_id}"
    return None


async def _execute_claimed_job(
    *,
    session_factory,
    runtime: AgentRuntime,
    job: JobQueueItem,
    worker_id: str,
    lease_seconds: int,
    lane_locks: dict[str, asyncio.Lock] | None = None,
) -> None:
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
        lane_key = await _resolve_lane_key(session_factory, job) if lane_locks is not None else None
        if lane_key and lane_locks is not None:
            lock = lane_locks[lane_key]
            async with lock:
                run_id = await _dispatch_job_body(
                    session_factory=session_factory,
                    runtime=runtime,
                    job=job,
                )
        else:
            run_id = await _dispatch_job_body(
                session_factory=session_factory,
                runtime=runtime,
                job=job,
            )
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


async def _dispatch_job_body(
    *,
    session_factory,
    runtime: AgentRuntime,
    job: JobQueueItem,
) -> str | None:
    if job.job_type in ("execute_run", "resume_run"):
        run_id = str(job.payload_json["run_id"])
        async with session_factory() as session:
            await runtime.execute_run(session, run_id)
        return run_id
    if job.job_type in ("execute_workflow_run", "resume_workflow_run"):
        workflow_run_id = str(job.payload_json["workflow_run_id"])
        async with session_factory() as session:
            await execute_workflow_run(
                session,
                workflow_run_id=workflow_run_id,
                runtime=runtime,
            )
        return None
    if job.job_type == "compact_conversation":
        conversation_id = str(job.payload_json["conversation_id"])
        trigger_run_id = job.payload_json.get("trigger_run_id")
        async with session_factory() as session:
            await run_background_compaction(
                session,
                conversation_id=conversation_id,
                settings=runtime._settings,
                secret_vault=runtime._vault,
                gateway_override=runtime._model_gateway_override,
                trigger_run_id=str(trigger_run_id) if trigger_run_id else None,
            )
        return None
    if job.job_type == "prepare_coding_task":
        task_id = str(job.payload_json["task_id"])
        async with session_factory() as session:
            await execute_prepare_coding_task(
                session,
                task_id=task_id,
                settings=runtime._settings,
                realtime_bus=runtime._realtime_bus,
            )
        return None
    if job.job_type == "run_coding_task_turn":
        task_id = str(job.payload_json["task_id"])
        turn_id = str(job.payload_json["turn_id"])
        async with session_factory() as session:
            await execute_coding_task_turn(
                session,
                task_id=task_id,
                turn_id=turn_id,
                runtime=runtime,
            )
        return None
    if job.job_type == "consolidate_episodic_memory":
        agent_id = str(job.payload_json["agent_id"])
        project_id = str(job.payload_json["project_id"])
        date_key = job.payload_json.get("date_key")
        async with session_factory() as session:
            agent = await session.get(AgentProfile, agent_id)
            if agent is not None:
                await consolidate_episodic_memory_for_agent(
                    session,
                    agent=agent,
                    project_id=project_id,
                    settings=runtime._settings,
                    secret_vault=runtime._vault,
                    gateway_override=runtime._model_gateway_override,
                    date_key=str(date_key) if date_key else None,
                )
        return None
    return None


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

    await _execute_claimed_job(
        session_factory=session_factory,
        runtime=runtime,
        job=job,
        worker_id=worker_id,
        lease_seconds=lease_seconds,
    )
    return True


async def run_worker_batch(
    *,
    session_factory,
    runtime: AgentRuntime,
    worker_id: str,
    max_concurrency: int = 6,
    lease_seconds: int = 45,
) -> int:
    """Reclama y ejecuta en paralelo hasta `max_concurrency` jobs pendientes."""
    claimed: list[JobQueueItem] = []
    for _ in range(max(1, max_concurrency)):
        async with session_factory() as session:
            job = await claim_next_job(session, worker_id=worker_id, lease_seconds=lease_seconds)
        if job is None:
            break
        claimed.append(job)

    if not claimed:
        return 0

    lane_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    await asyncio.gather(
        *(
            _execute_claimed_job(
                session_factory=session_factory,
                runtime=runtime,
                job=job,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                lane_locks=lane_locks,
            )
            for job in claimed
        )
    )
    return len(claimed)


async def _routines_scheduler_loop(
    *,
    session_factory,
    stop_event: asyncio.Event,
    interval_seconds: float,
) -> None:
    """Desacopla el tick de rutinas programadas del hot-path de reclamo de jobs."""
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                await tick_due_routines(session)
                await tick_due_workflows(session)
        except Exception:
            logger.warning("routine_tick_failed", exc_info=True)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=max(1.0, interval_seconds))
        except TimeoutError:
            continue


async def run_worker_loop(settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    engine = create_engine_from_settings(cfg)
    await init_db_schema(engine)
    session_factory = create_session_factory(engine)
    bus = get_realtime_bus(cfg.database_url)
    runtime = AgentRuntime(
        settings=cfg,
        secret_vault=SecretVault(cfg.master_key),
        realtime_bus=bus,
    )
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

    max_conc = max(1, cfg.worker_max_concurrency)
    semaphore = asyncio.Semaphore(max_conc)
    lane_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    in_flight: set[asyncio.Task[None]] = set()
    wake_event = asyncio.Event()
    wake_event.set()

    async def _listen_job_wakeups() -> None:
        async for _msg in bus.subscribe("ade_jobs", timeout_seconds=2.0):
            if stop_event.is_set():
                break
            wake_event.set()

    async def _run_job_slot(job: JobQueueItem) -> None:
        try:
            await _execute_claimed_job(
                session_factory=session_factory,
                runtime=runtime,
                job=job,
                worker_id=worker_id,
                lease_seconds=cfg.worker_lease_seconds,
                lane_locks=lane_locks,
            )
        finally:
            semaphore.release()
            wake_event.set()

    routines_task = asyncio.create_task(
        _routines_scheduler_loop(
            session_factory=session_factory,
            stop_event=stop_event,
            interval_seconds=cfg.worker_routine_tick_seconds,
        )
    )
    listener_task = asyncio.create_task(_listen_job_wakeups())
    channel_manager: ChannelBridgeManager | None = None
    if cfg.enable_channel_bridges:
        channel_manager = ChannelBridgeManager(
            session_factory=session_factory,
            settings=cfg,
            secret_vault=runtime._vault,
            realtime_bus=bus,
        )
        await channel_manager.start()

    logger.info("worker_started", worker_id=worker_id, max_concurrency=max_conc)
    try:
        while not stop_event.is_set():
            # Reclamar tantos jobs como slots disponibles haya
            claimed_any = False
            while not stop_event.is_set():
                if semaphore.locked():
                    break
                await semaphore.acquire()
                async with session_factory() as session:
                    job = await claim_next_job(
                        session,
                        worker_id=worker_id,
                        lease_seconds=cfg.worker_lease_seconds,
                    )
                if job is None:
                    semaphore.release()
                    break
                claimed_any = True
                task = asyncio.create_task(_run_job_slot(job))
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)

            if not claimed_any:
                wake_event.clear()
                wait_timeout = 2.0 if bus.is_postgres else cfg.worker_poll_interval_seconds
                with suppress(TimeoutError):
                    await asyncio.wait_for(wake_event.wait(), timeout=wait_timeout)
    finally:
        if channel_manager is not None:
            await channel_manager.stop()
        routines_task.cancel()
        listener_task.cancel()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        await asyncio.gather(routines_task, listener_task, return_exceptions=True)
        await runtime._tool_gateway.aclose()
        await engine.dispose()
        logger.info("worker_stopped", worker_id=worker_id)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_worker_loop())
