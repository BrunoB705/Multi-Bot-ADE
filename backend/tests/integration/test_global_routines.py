from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> object:
    db_file = tmp_path / "global_routines.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


def test_global_routines_crud_and_activate_in_project(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        login_res = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        assert login_res.status_code == 200

        p1 = client.post("/api/v1/projects", json={"name": "Proyecto Uno"}).json()["id"]
        p2 = client.post("/api/v1/projects", json={"name": "Proyecto Dos"}).json()["id"]
        bot2 = client.post(
            f"/api/v1/projects/{p2}/agents",
            json={"slug": "monitor", "name": "Monitor"},
        ).json()["id"]

        # Crear rutina global sin proyecto ni bot
        created = client.post(
            "/api/v1/routines/global",
            json={
                "name": "Resumen diario web",
                "instruction": "Revisar novedades y guardar reporte en reports/.",
                "interval_minutes": 120,
            },
        )
        assert created.status_code == 201
        gr_id = created.json()["id"]
        assert created.json()["name"] == "Resumen diario web"

        # Visible globalmente
        listed = client.get("/api/v1/routines/global")
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        # Editar rutina global
        patched = client.patch(
            f"/api/v1/routines/global/{gr_id}",
            json={"interval_minutes": 30},
        )
        assert patched.status_code == 200
        assert patched.json()["interval_minutes"] == 30

        # Activar en Proyecto Dos asignándola a @monitor
        activated = client.post(
            f"/api/v1/projects/{p2}/routines/from-global/{gr_id}",
            json={"agent_id": bot2, "start_immediately": False},
        )
        assert activated.status_code == 201
        assert activated.json()["project_id"] == p2
        assert activated.json()["agent_id"] == bot2
        assert activated.json()["interval_minutes"] == 30

        # Proyecto Uno sigue sin rutinas activas propias, pero ve la global
        assert client.get(f"/api/v1/projects/{p1}/routines").json() == []
        assert len(client.get(f"/api/v1/projects/{p2}/routines").json()) == 1

        # Eliminar rutina global
        deleted = client.delete(f"/api/v1/routines/global/{gr_id}")
        assert deleted.status_code == 204
        assert client.get("/api/v1/routines/global").json() == []
