from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.enums import RunStatus
from app.infrastructure.db.models import AgentRun
from app.infrastructure.queue.postgres_queue import claim_next_job, enqueue_job
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "fifo_queue.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


@pytest.mark.asyncio
async def test_agent_fifo_queue_pause_reorder_cancel_and_claim(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Cola FIFO"}).json()["id"]
        ag_paused = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder"},
        ).json()
        ag_free = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "qa", "name": "QA"},
        ).json()

        # Encolar 3 runs para `coder` y 1 para `qa`
        run_ids: list[str] = []
        async with app.state.session_factory() as session:
            for idx in range(3):
                run = AgentRun(
                    project_id=pid,
                    agent_id=ag_paused["id"],
                    status=RunStatus.QUEUED.value,
                    trigger_type="user_message",
                    input_json={"instruction": f"Tarea {idx + 1}"},
                )
                session.add(run)
                await session.flush()
                await enqueue_job(session, job_type="execute_run", payload={"run_id": run.id})
                run_ids.append(run.id)

            qa_run = AgentRun(
                project_id=pid,
                agent_id=ag_free["id"],
                status=RunStatus.QUEUED.value,
                trigger_type="user_message",
                input_json={"instruction": "Tarea QA"},
            )
            session.add(qa_run)
            await session.flush()
            await enqueue_job(session, job_type="execute_run", payload={"run_id": qa_run.id})
            qa_run_id = qa_run.id
            await session.commit()

        # 1. Pausar la cola de `coder`: `claim_next_job` debe saltarse `coder` y tomar `qa`
        pause_res = client.post(f"/api/v1/projects/{pid}/agents/{ag_paused['id']}/queue/pause")
        assert pause_res.status_code == 200
        assert pause_res.json()["paused"] is True
        assert len(pause_res.json()["queued_items"]) == 3

        # Verificar campos en `/agents`
        agents_list = client.get(f"/api/v1/projects/{pid}/agents").json()
        coder_item = next(a for a in agents_list if a["id"] == ag_paused["id"])
        assert coder_item["queue_paused"] is True
        assert coder_item["queued_count"] == 3

        async with app.state.session_factory() as session:
            claimed = await claim_next_job(session, worker_id="w-1")
            assert claimed is not None
            assert claimed.agent_id == ag_free["id"]
            assert claimed.payload_json["run_id"] == qa_run_id
            # Siguiente claim no debe tomar los de `coder` porque está pausado
            nothing = await claim_next_job(session, worker_id="w-1")
            assert nothing is None

        # 2. Reordenar poniendo el 3er run primero, y cancelar el 2do run
        reorder_res = client.patch(
            f"/api/v1/projects/{pid}/agents/{ag_paused['id']}/queue/reorder",
            json={"run_ids": [run_ids[2], run_ids[0], run_ids[1]]},
        )
        assert reorder_res.status_code == 200
        ordered_ids = [i["run_id"] for i in reorder_res.json()["queued_items"]]
        assert ordered_ids == [run_ids[2], run_ids[0], run_ids[1]]

        del_res = client.delete(
            f"/api/v1/projects/{pid}/agents/{ag_paused['id']}/queue/{run_ids[1]}"
        )
        assert del_res.status_code == 200
        assert [i["run_id"] for i in del_res.json()["queued_items"]] == [run_ids[2], run_ids[0]]

        # 3. Reanudar cola de `coder`: debe reclamar en el orden reordenado (run_ids[2] primero)
        resume_res = client.post(f"/api/v1/projects/{pid}/agents/{ag_paused['id']}/queue/resume")
        assert resume_res.status_code == 200
        assert resume_res.json()["paused"] is False

        async with app.state.session_factory() as session:
            first = await claim_next_job(session, worker_id="w-1")
            second = await claim_next_job(session, worker_id="w-1")
            third = await claim_next_job(session, worker_id="w-1")
            assert first is not None and first.payload_json["run_id"] == run_ids[2]
            assert second is not None and second.payload_json["run_id"] == run_ids[0]
            assert third is None
