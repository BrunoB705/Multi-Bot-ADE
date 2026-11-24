from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.queue.postgres_queue import claim_next_job, complete_job, enqueue_job
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY

PG_TEST_URL = os.getenv("ADE_TEST_POSTGRES_URL")


@pytest.mark.skipif(not PG_TEST_URL, reason="ADE_TEST_POSTGRES_URL no configurada")
async def test_postgres18_skip_locked_notify_and_full_flow(tmp_path: Path) -> None:
    assert PG_TEST_URL is not None
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=PG_TEST_URL,
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="pg18-test-secret",
        sandbox_root=tmp_path,
    )
    app = create_app(settings_override=settings)
    runtime = AgentRuntime(settings=settings, secret_vault=SecretVault(settings.master_key))

    with TestClient(app) as client:
        # 1. Concurrencia SKIP LOCKED real en PostgreSQL 18
        async with app.state.session_factory() as s_enq:
            j = await enqueue_job(s_enq, job_type="pg18_ping", payload={"ok": True})
            await s_enq.commit()

        async with app.state.session_factory() as s1, app.state.session_factory() as s2:
            c1 = await claim_next_job(s1, worker_id="pg-w1", lease_seconds=30)
            c2 = await claim_next_job(s2, worker_id="pg-w2", lease_seconds=30)
            assert c1 is not None and c1.id == j.id
            assert c2 is None
            await complete_job(s1, c1.id)

        # 2. Flujo API + Worker real sobre PostgreSQL 18
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "PG18 Real"}).json()["id"]
        aid = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "pgbot", "name": "PG Bot"},
        ).json()["id"]
        cid = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat PG18", "agent_ids": [aid]},
        ).json()["id"]

        res = client.post(
            f"/api/v1/projects/{pid}/conversations/{cid}/messages",
            json={"content": "Hola Postgres 18"},
        ).json()
        run_id = res["enqueued_run_ids"][0]

        processed = await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="pg18-worker",
        )
        assert processed is True

        runs = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert runs[run_id]["status"] == "completed"
        assert "Hola Postgres 18" in (runs[run_id]["result_text"] or "")
