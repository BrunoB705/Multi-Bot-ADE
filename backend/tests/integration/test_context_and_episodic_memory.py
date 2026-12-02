from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.enums import RunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import AgentProfile, AgentRun, Message, ProviderSession
from app.main import create_app
from app.runtime.context_builder import build_agent_context
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "context_episodic.db"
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
async def test_context_status_manual_compact_and_episodic_notes(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Contexto y Diario"}).json()["id"]
        agent = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder", "model_id": "gemini-2.5-pro"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Sala", "agent_ids": [agent["id"]]},
        ).json()

        today_key = utcnow().strftime("%Y-%m-%d")
        async with app.state.session_factory() as session:
            # Sembrar 5 mensajes y una sesión CLI activa
            for i in range(1, 6):
                session.add(
                    Message(
                        conversation_id=conv["id"],
                        sequence=i,
                        sender_type="user" if i % 2 else "agent",
                        sender_id=None if i % 2 else agent["id"],
                        message_type="chat" if i % 2 else "result",
                        content=f"Mensaje de prueba #{i} sobre arquitectura multiagente. " * 10,
                    )
                )
            session.add(
                ProviderSession(
                    project_id=pid,
                    conversation_id=conv["id"],
                    agent_id=agent["id"],
                    provider_type="gemini_acp",
                    external_session_id="gem-ses-99",
                    through_sequence=3,
                    status="active",
                )
            )
            # Dos runs completados de hoy para consolidar en memoria episódica
            r1 = AgentRun(
                project_id=pid,
                agent_id=agent["id"],
                conversation_id=conv["id"],
                status=RunStatus.COMPLETED.value,
                trigger_type="user_message",
                result_text="Migré la cola FIFO a prioridad por agente.",
            )
            r2 = AgentRun(
                project_id=pid,
                agent_id=agent["id"],
                conversation_id=conv["id"],
                status=RunStatus.COMPLETED.value,
                trigger_type="user_message",
                result_text="Verifiqué pytest con éxito.",
            )
            session.add_all([r1, r2])
            await session.commit()
            r1_id, r2_id = r1.id, r2.id

        # 1. Context status antes de compactar
        st_res = client.get(f"/api/v1/projects/{pid}/conversations/{conv['id']}/context-status")
        assert st_res.status_code == 200
        st = st_res.json()
        assert st["context_window_tokens"] == 1_000_000
        assert st["unsummarized_messages"] == 5
        assert st["has_cli_session"] is True
        assert st["estimated_tokens"] > 0

        # 2. Compactar manualmente: compacta mensajes y rota sesión CLI activa
        cmp_res = client.post(f"/api/v1/projects/{pid}/conversations/{conv['id']}/compact")
        assert cmp_res.status_code == 200
        cmp_data = cmp_res.json()
        assert cmp_data["compacted"] is True
        assert cmp_data["summary_version"] == 1
        assert cmp_data["rotated_cli_sessions"] == 1

        st_after = client.get(
            f"/api/v1/projects/{pid}/conversations/{conv['id']}/context-status"
        ).json()
        assert st_after["has_cli_session"] is False
        assert st_after["unsummarized_messages"] <= 2

        # 3. Consolidación episódica sin duplicados al re-ejecutar
        cons1 = client.post(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/episodic-notes/consolidate",
            json={"date_key": today_key},
        )
        assert cons1.status_code == 200
        note = cons1.json()
        assert note["date_key"] == today_key
        assert set(note["source_run_ids_json"]) == {r1_id, r2_id}
        assert "Migré la cola FIFO" in note["summary_md"]

        # Re-ejecutar no duplica líneas ni IDs
        cons2 = client.post(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/episodic-notes/consolidate",
            json={"date_key": today_key},
        )
        assert cons2.status_code == 200
        assert cons2.json()["summary_md"] == note["summary_md"]

        # 4. El diario episódico se inyecta en `build_agent_context`
        async with app.state.session_factory() as session:
            ag_row = await session.get(AgentProfile, agent["id"])
            assert ag_row is not None
            probe_run = AgentRun(
                project_id=pid,
                agent_id=agent["id"],
                conversation_id=conv["id"],
                status=RunStatus.QUEUED.value,
                trigger_type="user_message",
            )
            built = await build_agent_context(
                session, agent=ag_row, run=probe_run, settings=app.state.settings
            )
            blob = json.dumps(built.messages, ensure_ascii=False)
            assert "Diario episódico reciente del agente" in blob
            assert "Migré la cola FIFO" in blob

        # 5. Edición manual y eliminación de nota episódica
        upd = client.put(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/episodic-notes/{today_key}",
            json={"summary_md": "- Nota editada manualmente"},
        )
        assert upd.status_code == 200
        assert upd.json()["summary_md"] == "- Nota editada manualmente"

        del_res = client.delete(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/episodic-notes/{today_key}"
        )
        assert del_res.status_code == 204
        assert (
            client.get(f"/api/v1/projects/{pid}/agents/{agent['id']}/episodic-notes").json() == []
        )
