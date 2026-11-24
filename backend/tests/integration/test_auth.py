from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_test_app(tmp_path: Path):
    db_file = tmp_path / "test_auth.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    return create_app(settings_override=settings)


def test_auth_login_me_and_logout_flow(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        # Sin sesión -> 401
        assert client.get("/api/v1/auth/me").status_code == 401

        # Password incorrecta -> 401
        bad = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "wrong"},
        )
        assert bad.status_code == 401

        # Login válido -> 200 + cookie HttpOnly
        ok = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        assert ok.status_code == 200
        assert ok.json()["email"] == "owner@local.ade"
        assert ok.json()["is_owner"] is True

        # /me autorizado
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "owner@local.ade"

        # Logout revoca cookie
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert client.get("/api/v1/auth/me").status_code == 401
