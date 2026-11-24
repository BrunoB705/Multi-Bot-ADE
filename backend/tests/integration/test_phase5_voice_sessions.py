from __future__ import annotations

import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def test_voice_session_livekit_jwt_in_call_and_barge_in(tmp_path: Path) -> None:
    db_file = tmp_path / "voice.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        livekit_url="wss://lk.example.test",
        livekit_api_key="lk_key_test",
        livekit_api_secret="lk_secret_test_1234567890",
    )
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Sala Voz"}).json()["id"]
        a1 = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "investigador", "name": "Investigador"},
        ).json()["id"]
        a2 = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "operador", "name": "Operador"},
        ).json()["id"]

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "group", "title": "Daily Voz", "agent_ids": [a1, a2]},
        ).json()["id"]

        # 1. Iniciar llamada -> genera JWT LiveKit válido y agentes pasan a in_call
        vs = client.post(
            f"/api/v1/projects/{pid}/voice/sessions",
            json={"conversation_id": conv_id},
        )
        assert vs.status_code == 201
        vs_data = vs.json()
        assert vs_data["mode"] == "livekit"
        assert vs_data["access_token"] is not None
        jwt_parts = vs_data["access_token"].split(".")
        assert len(jwt_parts) == 3
        padded = jwt_parts[1] + "=" * (-len(jwt_parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
        assert claims["video"]["room"] == vs_data["room_name"]
        assert claims["iss"] == "lk_key_test"

        ag1 = client.get(f"/api/v1/projects/{pid}/agents/{a1}").json()
        assert ag1["observable_status"] == "in_call"

        # 2. Primer turno de voz a @investigador
        u1 = client.post(
            f"/api/v1/projects/{pid}/voice/sessions/{vs_data['id']}/utterance",
            json={"transcript": "@investigador revisá el estado", "interrupt_active": False},
        ).json()
        assert len(u1["enqueued_run_ids"]) == 1
        assert u1["active_speaker_agent_id"] == a1

        # 3. Barge-in (interrupción) dirigido a @operador cancela la corrida pendiente previa
        u2 = client.post(
            f"/api/v1/projects/{pid}/voice/sessions/{vs_data['id']}/utterance",
            json={"transcript": "@operador frená y prepará el plan", "interrupt_active": True},
        ).json()
        assert u1["enqueued_run_ids"][0] in u2["interrupted_run_ids"]
        assert u2["active_speaker_agent_id"] == a2

        # 4. Finalizar llamada -> agentes salen de in_call
        ended = client.post(
            f"/api/v1/projects/{pid}/voice/sessions/{vs_data['id']}/end"
        ).json()
        assert ended["status"] == "ended"
        ag1_after = client.get(f"/api/v1/projects/{pid}/agents/{a1}").json()
        assert ag1_after["observable_status"] != "in_call"
