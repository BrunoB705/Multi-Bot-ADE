from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import Approval
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


def _build_app(tmp_path: Path) -> tuple[FastAPI, Path, AgentRuntime]:
    """Levanta una app aislada con su sandbox y un runtime determinista."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    db_file = tmp_path / "approval_expiry.db"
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
    return app, sandbox, runtime


def _seed_project(client: TestClient) -> tuple[str, str]:
    """Crea proyecto, agente con `require_approval` en write_draft_report y conversación."""
    client.post(
        "/api/v1/auth/login",
        json={"email": "owner@local.ade", "password": "secret-password-123"},
    )
    project_id = client.post("/api/v1/projects", json={"name": "Proyecto Aprobaciones"}).json()[
        "id"
    ]
    agent_id = client.post(
        f"/api/v1/projects/{project_id}/agents",
        json={
            "slug": "redactor",
            "name": "Redactor",
            "system_instructions": "Redactás reportes de incidentes.",
            "model_id": "mock-default",
        },
    ).json()["id"]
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
    conv_id = client.post(
        f"/api/v1/projects/{project_id}/conversations",
        json={"type": "direct", "title": "Chat Aprobaciones", "agent_ids": [agent_id]},
    ).json()["id"]
    return project_id, conv_id


async def _expire_approval(app: FastAPI, approval_id: str) -> None:
    """Fuerza en la base que la aprobación haya vencido hace unos segundos."""
    async with app.state.session_factory() as session:
        appr = await session.get(Approval, approval_id)
        assert appr is not None
        appr.expires_at = utcnow() - timedelta(seconds=5)
        await session.commit()


async def _stored_expires_at(app: FastAPI, approval_id: str) -> datetime | None:
    """Lee el `expires_at` persistido, sin pasar por el contrato HTTP."""
    async with app.state.session_factory() as session:
        appr = await session.get(Approval, approval_id)
        assert appr is not None
        return appr.expires_at


async def test_decidir_aprobacion_vencida_devuelve_409_y_la_marca_expirada(
    tmp_path: Path,
) -> None:
    """Una aprobación pendiente pero vencida no puede decidirse: queda `expired`."""
    app, _sandbox, runtime = _build_app(tmp_path)

    with TestClient(app) as client:
        project_id, conv_id = _seed_project(client)
        client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Por favor escribir reporte del incidente"},
        )
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-expiry"
        )

        pending = client.get(f"/api/v1/projects/{project_id}/approvals?status=pending").json()
        assert len(pending) == 1
        approval = pending[0]

        await _expire_approval(app, approval["id"])

        rejected = client.post(
            f"/api/v1/projects/{project_id}/approvals/{approval['id']}/decide",
            json={
                "decision": "approved",
                "expected_args_sha256": approval["args_sha256"],
            },
        )
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == "La aprobación expiró"

        stored = client.get(f"/api/v1/projects/{project_id}/approvals").json()
        assert len(stored) == 1
        assert stored[0]["status"] == "expired"

        # Una segunda decisión sobre la aprobación ya expirada mantiene el mensaje claro.
        again = client.post(
            f"/api/v1/projects/{project_id}/approvals/{approval['id']}/decide",
            json={"decision": "approved"},
        )
        assert again.status_code == 409
        assert again.json()["detail"] == "La aprobación expiró"


async def test_aprobacion_aprobada_y_luego_vencida_no_escribe_el_archivo(
    tmp_path: Path,
) -> None:
    """Aprobar y dejar vencer la aprobación impide ejecutar la herramienta al reanudar."""
    app, sandbox, runtime = _build_app(tmp_path)

    with TestClient(app) as client:
        project_id, conv_id = _seed_project(client)
        run_id = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Por favor escribir reporte del incidente"},
        ).json()["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-expiry"
        )

        approval = client.get(f"/api/v1/projects/{project_id}/approvals?status=pending").json()[0]
        approved = client.post(
            f"/api/v1/projects/{project_id}/approvals/{approval['id']}/decide",
            json={
                "decision": "approved",
                "decision_note": "Autorizado antes del vencimiento",
                "expected_args_sha256": approval["args_sha256"],
            },
        )
        assert approved.status_code == 200

        # Vence después de la aprobación: la expiración gana sobre APPROVED.
        await _expire_approval(app, approval["id"])
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-expiry"
        )

        assert not (sandbox / "drafts" / "reporte_incidente_12.md").exists()
        execs = client.get(f"/api/v1/projects/{project_id}/runs/{run_id}/tool-executions").json()
        assert len(execs) == 1
        assert execs[0]["status"] == "failed"
        assert execs[0]["error_message"] == "La aprobación expiró"


async def test_aprobacion_vigente_se_consume_y_ejecuta(tmp_path: Path) -> None:
    """Caso feliz: una aprobación dentro del TTL se consume y escribe el borrador."""
    app, sandbox, runtime = _build_app(tmp_path)

    with TestClient(app) as client:
        project_id, conv_id = _seed_project(client)
        run_id = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Por favor escribir reporte del incidente"},
        ).json()["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-expiry"
        )

        approval = client.get(f"/api/v1/projects/{project_id}/approvals?status=pending").json()[0]
        # La creación de la aprobación ya persiste un vencimiento futuro.
        expires_at = await _stored_expires_at(app, approval["id"])
        assert expires_at is not None
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        assert expires_at > utcnow()

        approved = client.post(
            f"/api/v1/projects/{project_id}/approvals/{approval['id']}/decide",
            json={
                "decision": "approved",
                "decision_note": "Dentro de plazo",
                "expected_args_sha256": approval["args_sha256"],
            },
        )
        assert approved.status_code == 200

        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-expiry"
        )

        draft_path = sandbox / "drafts" / "reporte_incidente_12.md"
        assert draft_path.exists()
        stored = client.get(f"/api/v1/projects/{project_id}/approvals").json()[0]
        assert stored["consumed_at"] is not None
        execs = client.get(f"/api/v1/projects/{project_id}/runs/{run_id}/tool-executions").json()
        assert len(execs) == 1
        assert execs[0]["status"] == "succeeded"
