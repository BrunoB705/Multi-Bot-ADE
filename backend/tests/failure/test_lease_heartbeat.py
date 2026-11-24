from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    ExecutionEvent,
    JobQueueItem,
    Message,
    Project,
    ToolExecution,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.queue.postgres_queue import (
    claim_next_job,
    enqueue_job,
    heartbeat_job,
    reconcile_orphaned_jobs,
)
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


async def _prepare_environment(
    db_file: Path,
) -> tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Crea una base SQLite temporal con el esquema completo."""
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    return settings, engine, create_session_factory(engine)


async def _seed_run(session: AsyncSession, *, status: RunStatus) -> AgentRun:
    """Crea usuario, proyecto, agente y un run en el estado pedido."""
    user = User(email=f"u-{status.value}@local.ade", display_name="U", password_hash="x")
    session.add(user)
    await session.flush()
    project = Project(owner_user_id=user.id, name="P")
    session.add(project)
    await session.flush()
    agent = AgentProfile(project_id=project.id, slug="bot1", name="Bot 1")
    session.add(agent)
    await session.flush()
    run = AgentRun(project_id=project.id, agent_id=agent.id, status=status.value)
    session.add(run)
    await session.flush()
    return run


async def _get_job(session: AsyncSession, job_id: str) -> JobQueueItem:
    return (
        await session.execute(select(JobQueueItem).where(JobQueueItem.id == job_id))
    ).scalar_one()


class _BlockingRuntime(AgentRuntime):
    """Runtime real cuyo `execute_run` se bloquea hasta que el test lo libera."""

    def __init__(self, *, settings: Settings, secret_vault: SecretVault) -> None:
        super().__init__(settings=settings, secret_vault=secret_vault)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def execute_run(self, session: AsyncSession, run_id: str) -> AgentRun:
        self.started.set()
        await self.release.wait()
        run = await session.get(AgentRun, run_id)
        assert run is not None
        return run


async def test_heartbeat_job_extends_lease_and_rejects_other_worker(tmp_path: Path) -> None:
    _, engine, sf = await _prepare_environment(tmp_path / "heartbeat.db")
    try:
        async with sf() as s:
            job = await enqueue_job(s, job_type="execute_run", payload={"run_id": "r1"})
            await s.commit()
            claimed = await claim_next_job(s, worker_id="w1", lease_seconds=10)
            assert claimed is not None
            original_locked_until = claimed.locked_until
            assert original_locked_until is not None

            renewed = await heartbeat_job(s, job_id=job.id, worker_id="w1", lease_seconds=90)
            assert renewed is True
            await s.refresh(job)
            renewed_locked_until = job.locked_until
            assert renewed_locked_until is not None
            assert renewed_locked_until > original_locked_until

            # Otro worker no puede renovar ni robar el lease.
            stolen = await heartbeat_job(s, job_id=job.id, worker_id="w2", lease_seconds=90)
            assert stolen is False
            await s.refresh(job)
            assert job.locked_until == renewed_locked_until
    finally:
        await engine.dispose()


async def test_reconcile_requeues_run_stuck_in_running(tmp_path: Path) -> None:
    _, engine, sf = await _prepare_environment(tmp_path / "reconcile.db")
    try:
        async with sf() as s:
            run = await _seed_run(s, status=RunStatus.RUNNING)
            job = await enqueue_job(
                s,
                job_type="execute_run",
                payload={"run_id": run.id},
                max_attempts=3,
            )
            await s.commit()

            claimed = await claim_next_job(s, worker_id="dead-worker", lease_seconds=1)
            assert claimed is not None
            claimed.locked_until = utcnow() - timedelta(seconds=10)
            await s.commit()

            assert await reconcile_orphaned_jobs(s) == 1

            await s.refresh(job)
            assert job.status == JobStatus.PENDING.value
            await s.refresh(run)
            assert run.status == RunStatus.QUEUED.value

            events = (
                (await s.execute(select(ExecutionEvent).where(ExecutionEvent.run_id == run.id)))
                .scalars()
                .all()
            )
            assert events == []
    finally:
        await engine.dispose()


async def test_execute_run_leaves_running_and_terminal_runs_untouched(tmp_path: Path) -> None:
    settings, engine, sf = await _prepare_environment(tmp_path / "guard.db")
    runtime = AgentRuntime(settings=settings, secret_vault=SecretVault(settings.master_key))
    try:
        async with sf() as s:
            running = await _seed_run(s, status=RunStatus.RUNNING)
            terminal = await _seed_run(s, status=RunStatus.COMPLETED)
            await s.commit()

            untouched = await runtime.execute_run(s, running.id)
            assert untouched.status == RunStatus.RUNNING.value
            assert untouched.started_at is None
            assert untouched.finished_at is None

            closed = await runtime.execute_run(s, terminal.id)
            assert closed.status == RunStatus.COMPLETED.value
            assert closed.finished_at is None

            assert (await s.execute(select(Message))).scalars().all() == []
            assert (await s.execute(select(ExecutionEvent))).scalars().all() == []
            assert (await s.execute(select(ToolExecution))).scalars().all() == []
    finally:
        await engine.dispose()


async def test_slow_run_keeps_lease_alive_for_whole_execution(tmp_path: Path) -> None:
    settings, engine, sf = await _prepare_environment(tmp_path / "worker.db")
    runtime = _BlockingRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
    )
    lease_seconds = 2
    worker_task: asyncio.Task[bool] | None = None
    try:
        async with sf() as s:
            run = await _seed_run(s, status=RunStatus.QUEUED)
            job = await enqueue_job(s, job_type="execute_run", payload={"run_id": run.id})
            await s.commit()

        worker_task = asyncio.create_task(
            run_worker_once(
                session_factory=sf,
                runtime=runtime,
                worker_id="w1",
                lease_seconds=lease_seconds,
            )
        )
        await asyncio.wait_for(runtime.started.wait(), timeout=5)

        async with sf() as s:
            locked_at_claim = (await _get_job(s, job.id)).locked_until
            assert locked_at_claim is not None

        # Más allá del lease original: sin heartbeat el job ya estaría huérfano.
        await asyncio.sleep(lease_seconds + 0.5)

        async with sf() as s:
            assert await reconcile_orphaned_jobs(s) == 0
            assert await claim_next_job(s, worker_id="w2", lease_seconds=lease_seconds) is None
            current_locked_until = (await _get_job(s, job.id)).locked_until
            assert current_locked_until is not None
            assert current_locked_until > locked_at_claim

        runtime.release.set()
        assert await asyncio.wait_for(worker_task, timeout=5) is True

        async with sf() as s:
            final = await _get_job(s, job.id)
            assert final.status == JobStatus.COMPLETED.value
            assert final.locked_until is None
    finally:
        runtime.release.set()
        if worker_task is not None and not worker_task.done():
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
        await engine.dispose()
