from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_group_presets.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    return TestClient(app)


def _login(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@local.ade", "password": "secret-password-123"},
    )
    assert res.status_code == 200


def test_add_participants_to_group_conversation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        _login(client)
        project_id = client.post(
            "/api/v1/projects",
            json={"name": "Proyecto Grupal"},
        ).json()["id"]

        a1 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "coder", "name": "Coder"},
        ).json()["id"]
        a2 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "qa", "name": "QA"},
        ).json()["id"]
        a3 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "reviewer", "name": "Reviewer"},
        ).json()["id"]

        # Crear sala grupal inicial con a1 y a2
        group_res = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={
                "type": "group",
                "title": "Sala Dev",
                "agent_ids": [a1, a2],
            },
        )
        assert group_res.status_code == 201
        conv_id = group_res.json()["id"]
        assert set(group_res.json()["participant_agent_ids"]) == {a1, a2}

        # Añadir a3 (y repetir a1 para validar idempotencia)
        add_res = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/participants",
            json={"agent_ids": [a3, a1]},
        )
        assert add_res.status_code == 200
        assert add_res.json()["participant_agent_ids"] == [a1, a2, a3]

        # Verificar que el nuevo agente puede recibir menciones @reviewer en la sala
        msg_res = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "@reviewer revisá el último cambio"},
        )
        assert msg_res.status_code == 201
        body = msg_res.json()
        assert body["mentioned_slugs"] == ["reviewer"]
        assert len(body["enqueued_run_ids"]) == 1

        # Verificar que no se pueden añadir participantes a un chat 1:1
        direct_res = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "Directo", "agent_ids": [a1]},
        )
        assert direct_res.status_code == 201
        direct_id = direct_res.json()["id"]
        bad_direct = client.post(
            f"/api/v1/projects/{project_id}/conversations/{direct_id}/participants",
            json={"agent_ids": [a2]},
        )
        assert bad_direct.status_code == 400

        # Verificar que rechaza agentes de otro proyecto
        other_project_id = client.post(
            "/api/v1/projects",
            json={"name": "Otro Proyecto"},
        ).json()["id"]
        other_agent_id = client.post(
            f"/api/v1/projects/{other_project_id}/agents",
            json={"slug": "externo", "name": "Externo"},
        ).json()["id"]
        bad_agent = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/participants",
            json={"agent_ids": [other_agent_id]},
        )
        assert bad_agent.status_code == 400


def test_agent_skill_presets_endpoint(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        _login(client)
        project_id = client.post(
            "/api/v1/projects",
            json={"name": "Proyecto Presets"},
        ).json()["id"]

        res = client.get(f"/api/v1/projects/{project_id}/agents/presets")
        assert res.status_code == 200
        presets = res.json()
        slugs = {p["slug"] for p in presets}
        assert {
            "coder",
            "backend",
            "frontend",
            "qa",
            "reviewer",
            "researcher",
            "coordinator",
            "monitor",
            "instructor",
        }.issubset(slugs)
        coder = next(p for p in presets if p["slug"] == "coder")
        assert coder["name"] == "Implementador"
        assert coder["skill_filename"] == "coder.SKILL.md"
        assert "@coder" in coder["system_instructions"]
        assert "sandbox.read_file" in coder["recommended_tools"]
