from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from app.core.config import Settings
from app.domain.enums import JobStatus, RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentProfile, AgentRun, ExecutionEvent, Project, User
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.queue.postgres_queue import (
    claim_next_job,
    complete_job,
    enqueue_job,
    fail_job,
    reconcile_orphaned_jobs,
)
from tests.helpers import TEST_MASTER_KEY


async def test_queue_enqueue_claim_retry_and_orphan_reconciliation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_queue.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    sf = create_session_factory(engine)

    try:
        async with sf() as s:
            job = await enqueue_job(s, job_type="execute_run", payload={"run_id": "r1"})
            await s.commit()
            assert job.status == JobStatus.PENDING.value

        # Dos workers compiten; solo uno obtiene el job
        async with sf() as s1, sf() as s2:
            c1 = await claim_next_job(s1, worker_id="w1", lease_seconds=30)
            c2 = await claim_next_job(s2, worker_id="w2", lease_seconds=30)
            assert c1 is not None
            assert c2 is None
            assert c1.worker_id == "w1"
            assert c1.attempts == 1

            # Completar
            await complete_job(s1, c1.id)

        # Simular caída de worker con lease vencido en su último intento
        async with sf() as s:
            u = User(email="u@local.ade", display_name="U", password_hash="x")
            s.add(u)
            await s.flush()
            p = Project(owner_user_id=u.id, name="P")
            s.add(p)
            await s.flush()
            a = AgentProfile(project_id=p.id, slug="bot1", name="Bot 1")
            s.add(a)
            await s.flush()
            run = AgentRun(
                project_id=p.id,
                agent_id=a.id,
                status=RunStatus.RUNNING.value,
            )
            s.add(run)
            await s.flush()

            await enqueue_job(
                s,
                job_type="execute_run",
                payload={"run_id": run.id},
                max_attempts=1,
            )
            await s.commit()

            claimed = await claim_next_job(s, worker_id="dead-worker", lease_seconds=1)
            assert claimed is not None
            claimed.locked_until = utcnow() - timedelta(seconds=10)
            await s.commit()

            reconciled = await reconcile_orphaned_jobs(s)
            assert reconciled == 1

            refreshed_run = await s.get(AgentRun, run.id)
            assert refreshed_run is not None
            assert refreshed_run.status == RunStatus.FAILED.value

            events = (
                await s.execute(select(ExecutionEvent).where(ExecutionEvent.run_id == run.id))
            ).scalars().all()
            assert len(events) == 1
            assert events[0].event_type == "run_failed"

        # Verificar retry y dead-letter
        async with sf() as s:
            j = await enqueue_job(s, job_type="ping", payload={}, max_attempts=2)
            await s.commit()
            claimed = await claim_next_job(s, worker_id="w1")
            assert claimed is not None
            next_state = await fail_job(s, j.id, "timeout transitorio")
            assert next_state == JobStatus.PENDING
    finally:
        await engine.dispose()
        await asyncio.sleep(0)
