from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "onboarding.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


def test_onboarding_status_and_bootstrap_dev_team(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )

        st_before = client.get("/api/v1/workspace/onboarding-status")
        assert st_before.status_code == 200
        data_before = st_before.json()
        assert data_before["needs_onboarding"] is True
        assert data_before["projects_count"] == 0
        assert len(data_before["detected_clis"]) == 5
        preset_ids = {p["id"] for p in data_before["team_presets"]}
        assert {"dev_team", "fullstack_team", "research_team", "solo_coder"} <= preset_ids

        boot = client.post(
            "/api/v1/workspace/onboarding/bootstrap",
            json={
                "project_name": "Proyecto Alpha",
                "project_description": "Workspace inicial",
                "team_preset": "dev_team",
                "provider_mode": "create",
                "provider_name": "Claude Code Local",
                "provider_type": "claude_code_cli",
                "provider_base_url": "",
                "model_id": "sonnet",
            },
        )
        assert boot.status_code == 201
        res = boot.json()
        assert res["project_name"] == "Proyecto Alpha"
        assert res["provider_id"] is not None
        assert res["agent_slugs"] == ["coordinator", "coder", "reviewer", "qa"]
        assert len(res["agent_ids"]) == 4

        st_after = client.get("/api/v1/workspace/onboarding-status").json()
        assert st_after["needs_onboarding"] is False
        assert st_after["projects_count"] == 1
        assert st_after["agents_count"] == 4

        convs = client.get(f"/api/v1/projects/{res['project_id']}/conversations").json()
        assert len(convs) == 1
        assert convs[0]["id"] == res["conversation_id"]
        assert convs[0]["type"] == "group"


def test_onboarding_bootstrap_demo_solo_coder(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )

        boot = client.post(
            "/api/v1/workspace/onboarding/bootstrap",
            json={
                "project_name": "Demo Solo",
                "team_preset": "solo_coder",
                "provider_mode": "demo",
            },
        )
        assert boot.status_code == 201
        res = boot.json()
        assert res["provider_id"] is None
        assert res["agent_slugs"] == ["coder"]

        agents = client.get(f"/api/v1/projects/{res['project_id']}/agents").json()
        assert len(agents) == 1
        assert agents[0]["model_id"] == "mock-default"

        convs = client.get(f"/api/v1/projects/{res['project_id']}/conversations").json()
        assert len(convs) == 1
        assert convs[0]["type"] == "direct"
