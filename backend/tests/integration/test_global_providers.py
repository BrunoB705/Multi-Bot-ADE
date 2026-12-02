from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> object:
    db_file = tmp_path / "global_providers.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


def test_global_providers_shared_across_projects(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:  # type: ignore[arg-type]
        login_res = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        assert login_res.status_code == 200

        p1 = client.post("/api/v1/projects", json={"name": "Proyecto Alfa"}).json()["id"]
        p2 = client.post("/api/v1/projects", json={"name": "Proyecto Beta"}).json()["id"]

        created = client.post(
            f"/api/v1/projects/{p1}/providers",
            json={
                "name": "OpenCode Global",
                "provider_type": "opencode_cli",
                "base_url": "opencode://cli",
            },
        )
        assert created.status_code == 201
        prov_id = created.json()["id"]
        assert created.json()["project_id"] is None

        # Visible desde Proyecto Beta también
        p2_providers = client.get(f"/api/v1/projects/{p2}/providers").json()
        assert len(p2_providers) == 1
        assert p2_providers[0]["id"] == prov_id

        # Asignable a un agente de Proyecto Beta y al Turn Director de Proyecto Beta
        agent_res = client.post(
            f"/api/v1/projects/{p2}/agents",
            json={
                "slug": "coder",
                "name": "Coder",
                "provider_connection_id": prov_id,
                "model_id": "deepseek-v4.1-flash",
            },
        )
        assert agent_res.status_code == 201
        assert agent_res.json()["provider_connection_id"] == prov_id

        proj_patch = client.patch(
            f"/api/v1/projects/{p2}",
            json={
                "turn_director_provider_connection_id": prov_id,
                "turn_director_model_id": "glm-5.3",
            },
        )
        assert proj_patch.status_code == 200
        assert proj_patch.json()["turn_director_provider_connection_id"] == prov_id

        # Editar y eliminar desde Proyecto Beta también funciona
        prov_patch = client.patch(
            f"/api/v1/projects/{p2}/providers/{prov_id}",
            json={"name": "OpenCode Global Editado"},
        )
        assert prov_patch.status_code == 200
        assert prov_patch.json()["name"] == "OpenCode Global Editado"

        del_res = client.delete(f"/api/v1/projects/{p2}/providers/{prov_id}")
        assert del_res.status_code == 204
        assert client.get(f"/api/v1/projects/{p1}/providers").json() == []
