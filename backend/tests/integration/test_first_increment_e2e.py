from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


async def test_first_increment_full_vertical_flow(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "incident_12.md").write_text(
        "ERROR webhook_timeout order_id=ord_98412",
        encoding="utf-8",
    )

    db_file = tmp_path / "vertical.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox,
    )
    app = create_app(settings_override=settings)
    runtime = AgentRuntime(settings=settings, secret_vault=SecretVault(settings.master_key))

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )

        project_id = client.post(
            "/api/v1/projects",
            json={"name": "Proyecto Vertical"},
        ).json()["id"]

        agent_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "slug": "investigador",
                "name": "Investigador",
                "system_instructions": "Analizás incidentes.",
                "model_id": "mock-default",
            },
        ).json()["id"]

        conv_id = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "Chat 1:1", "agent_ids": [agent_id]},
        ).json()["id"]

        # 1. Idempotencia en POST /messages
        r1 = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            headers={"Idempotency-Key": "msg-key-001"},
            json={"content": "Por favor leer incidente 12"},
        )
        r2 = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            headers={"Idempotency-Key": "msg-key-001"},
            json={"content": "Por favor leer incidente 12"},
        )
        assert r1.status_code == 201
        assert r1.json() == r2.json()
        run1_id = r1.json()["enqueued_run_ids"][0]

        # 2. Sin permiso -> ToolGateway bloquea sandbox.read_file
        processed = await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-test",
        )
        assert processed is True
        execs = client.get(
            f"/api/v1/projects/{project_id}/runs/{run1_id}/tool-executions"
        ).json()
        assert len(execs) == 1
        assert execs[0]["status"] == "permission_denied"

        # 3. Conceder permiso allow_auto a sandbox.read_file -> ahora sí lee el archivo
        assert (
            client.put(
                f"/api/v1/projects/{project_id}/agents/{agent_id}/permissions",
                json={
                    "tool_name": "sandbox",
                    "action_name": "read_file",
                    "policy": "allow_auto",
                },
            ).status_code
            == 200
        )
        r_read = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "leer incidente 12 nuevamente"},
        )
        run2_id = r_read.json()["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-test",
        )
        execs2 = client.get(
            f"/api/v1/projects/{project_id}/runs/{run2_id}/tool-executions"
        ).json()
        assert execs2[0]["status"] == "succeeded"
        assert "ord_98412" in execs2[0]["result_json"]["content"]

        # 4. Herramienta de riesgo alto -> pausa en awaiting_approval y reanuda tras aprobación
        assert (
            client.put(
                f"/api/v1/projects/{project_id}/agents/{agent_id}/permissions",
                json={
                    "tool_name": "sandbox",
                    "action_name": "write_draft_report",
                    "policy": "require_approval",
                },
            ).status_code
            == 200
        )
        r_write = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Por favor escribir reporte del incidente"},
        )
        run3_id = r_write.json()["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-test",
        )

        # Estado observable del agente debe ser awaiting_approval
        agent_now = client.get(f"/api/v1/projects/{project_id}/agents/{agent_id}").json()
        assert agent_now["observable_status"] == "awaiting_approval"

        approvals = client.get(
            f"/api/v1/projects/{project_id}/approvals?status=pending"
        ).json()
        assert len(approvals) == 1
        appr = approvals[0]
        assert appr["run_id"] == run3_id

        # Hash incorrecto -> 409
        bad_hash = client.post(
            f"/api/v1/projects/{project_id}/approvals/{appr['id']}/decide",
            json={"decision": "approved", "expected_args_sha256": "0" * 64},
        )
        assert bad_hash.status_code == 409

        # Aprobar con hash válido -> re-encola y ejecuta una única vez
        ok_dec = client.post(
            f"/api/v1/projects/{project_id}/approvals/{appr['id']}/decide",
            json={
                "decision": "approved",
                "decision_note": "Revisado y autorizado",
                "expected_args_sha256": appr["args_sha256"],
            },
        )
        assert ok_dec.status_code == 200

        await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-test",
        )

        draft_path = sandbox / "drafts" / "reporte_incidente_12.md"
        assert draft_path.exists()
        assert "circuit breaker" in draft_path.read_text(encoding="utf-8")

        approvals_after = client.get(f"/api/v1/projects/{project_id}/approvals").json()
        assert approvals_after[0]["consumed_at"] is not None

        # 5. Operación crítica bloqueada incondicionalmente
        r_crit = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Por favor borrar todo"},
        )
        run4_id = r_crit.json()["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-test",
        )
        execs4 = client.get(
            f"/api/v1/projects/{project_id}/runs/{run4_id}/tool-executions"
        ).json()
        assert execs4[0]["status"] == "permission_denied"

        # 6. Cancelación cooperativa de una corrida en cola
        r_cancel = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Hola para cancelar"},
        )
        run5_id = r_cancel.json()["enqueued_run_ids"][0]
        cancelled = client.post(f"/api/v1/projects/{project_id}/runs/{run5_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"

        # 7. SSE replay con Last-Event-ID
        all_events = client.get(
            f"/api/v1/projects/{project_id}/runs/{run3_id}/events"
        ).json()
        assert len(all_events) >= 3
        sse_resp = client.get(
            f"/api/v1/projects/{project_id}/events/stream?once=true",
            headers={"Last-Event-ID": all_events[0]["id"]},
        )
        assert sse_resp.status_code == 200
        assert "text/event-stream" in sse_resp.headers["content-type"]
        assert all_events[0]["id"] not in sse_resp.text
        assert all_events[-1]["id"] in sse_resp.text
