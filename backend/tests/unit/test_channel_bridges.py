from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.enums import ApprovalStatus, RiskLevel
from app.infrastructure.channels.base import (
    chunk_text_for_platform,
    is_external_user_allowed,
    parse_approval_callback,
)
from app.infrastructure.channels.discord_bridge import DiscordBridge
from app.infrastructure.channels.telegram_bridge import TelegramBridge
from app.infrastructure.db.models import AgentRun, Approval, ToolExecution
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "channels.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


def test_channel_helpers_fail_closed_chunking_and_callbacks() -> None:
    assert is_external_user_allowed("123", []) is False
    assert is_external_user_allowed("", ["123"]) is False
    assert is_external_user_allowed("123", ["123", "456"]) is True
    assert is_external_user_allowed("999", ["123"]) is False

    chunks = chunk_text_for_platform("Hola\n\n" + ("A" * 50) + "\n" + ("B" * 50), max_len=40)
    assert len(chunks) >= 3
    assert all(len(c) <= 40 for c in chunks)

    assert parse_approval_callback("appr:approve:apr-1") == (ApprovalStatus.APPROVED, "apr-1")
    assert parse_approval_callback("appr:reject:apr-2") == (ApprovalStatus.REJECTED, "apr-2")
    assert parse_approval_callback("invalid") is None


@pytest.mark.asyncio
async def test_telegram_and_discord_bridge_dispatch_and_approvals(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Canal Externo"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Sala Canal", "agent_ids": [ag["id"]]},
        ).json()

        tg_calls: list[tuple[str, dict[str, Any]]] = []

        def tg_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8")) if request.content else {}
            tg_calls.append((request.url.path, body))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 10}})

        bridge_tg = TelegramBridge(
            token="123:TG_FAKE",
            session_factory=app.state.session_factory,
            allowed_user_ids=["tg-user-1"],
            default_project_id=pid,
            default_conversation_id=conv["id"],
            http_transport=httpx.MockTransport(tg_handler),
        )

        # Usuario no autorizado -> fail-closed
        res_unauth = await bridge_tg.handle_update(
            {
                "message": {
                    "message_id": 1,
                    "from": {"id": 99999},
                    "chat": {"id": 777},
                    "text": "Hola",
                }
            }
        )
        assert res_unauth == "ignored_unauthorized"
        assert tg_calls == []

        # /status autorizado
        res_status = await bridge_tg.handle_update(
            {
                "message": {
                    "message_id": 2,
                    "from": {"id": "tg-user-1"},
                    "chat": {"id": 777},
                    "text": "/status",
                }
            }
        )
        assert res_status == "status"
        assert any(path.endswith("/sendMessage") for path, _ in tg_calls)

        # Mensaje normal encola run en la conversación
        res_msg = await bridge_tg.handle_update(
            {
                "message": {
                    "message_id": 3,
                    "from": {"id": "tg-user-1"},
                    "chat": {"id": 777},
                    "text": "@coder Revisá README.md",
                }
            }
        )
        assert res_msg == "dispatched:1"

        msgs = client.get(f"/api/v1/projects/{pid}/conversations/{conv['id']}/messages").json()
        assert any(
            m["content"] == "@coder Revisá README.md"
            and ((m.get("metadata_json") or {}).get("channel_bridge") or {}).get("platform")
            == "telegram"
            for m in msgs
        )

        # Crear Approval pendiente para probar botón en Telegram y en Discord
        async with app.state.session_factory() as db_session:
            run_row = AgentRun(
                project_id=pid,
                conversation_id=conv["id"],
                agent_id=ag["id"],
                status="awaiting_approval",
            )
            db_session.add(run_row)
            await db_session.flush()
            tex_tg = ToolExecution(
                project_id=pid,
                run_id=run_row.id,
                agent_id=ag["id"],
                tool_name="git",
                action_name="push",
                idempotency_key="tg-idem-1",
                risk_level=RiskLevel.MEDIUM.value,
            )
            tex_dc = ToolExecution(
                project_id=pid,
                run_id=run_row.id,
                agent_id=ag["id"],
                tool_name="git",
                action_name="push",
                idempotency_key="dc-idem-1",
                risk_level=RiskLevel.MEDIUM.value,
            )
            db_session.add(tex_tg)
            db_session.add(tex_dc)
            await db_session.flush()
            appr_tg = Approval(
                project_id=pid,
                run_id=run_row.id,
                tool_execution_id=tex_tg.id,
                agent_id=ag["id"],
                tool_name="git",
                action_name="push",
                risk_level=RiskLevel.MEDIUM.value,
                args_sha256="a" * 64,
                status=ApprovalStatus.PENDING.value,
            )
            appr_dc = Approval(
                project_id=pid,
                run_id=run_row.id,
                tool_execution_id=tex_dc.id,
                agent_id=ag["id"],
                tool_name="git",
                action_name="push",
                risk_level=RiskLevel.MEDIUM.value,
                args_sha256="b" * 64,
                status=ApprovalStatus.PENDING.value,
            )
            db_session.add(appr_tg)
            db_session.add(appr_dc)
            await db_session.commit()
            appr_tg_id = appr_tg.id
            appr_dc_id = appr_dc.id

        res_cb = await bridge_tg.handle_update(
            {
                "callback_query": {
                    "id": "cb-1",
                    "from": {"id": "tg-user-1"},
                    "data": f"appr:approve:{appr_tg_id}",
                    "message": {"chat": {"id": 777}},
                }
            }
        )
        assert res_cb == "approval_resolved"

        # Discord Bridge
        bridge_dc = DiscordBridge(
            token="DC_FAKE",
            session_factory=app.state.session_factory,
            allowed_user_ids=["dc-user-1"],
            default_project_id=pid,
            default_conversation_id=conv["id"],
        )
        status_bot, _ = await bridge_dc.handle_incoming_message(
            author_id="dc-user-1",
            channel_id="chan-1",
            content="hola",
            is_bot=True,
        )
        assert status_bot == "ignored_bot"

        status_unauth, _ = await bridge_dc.handle_incoming_message(
            author_id="intruder",
            channel_id="chan-1",
            content="hola",
        )
        assert status_unauth == "ignored_unauthorized"

        status_cmd, summary = await bridge_dc.handle_incoming_message(
            author_id="dc-user-1",
            channel_id="chan-1",
            content="!status",
        )
        assert status_cmd == "status"
        assert summary and "Bots (1): @coder" in summary

        status_dc_msg, _ = await bridge_dc.handle_incoming_message(
            author_id="dc-user-1",
            channel_id="chan-1",
            content="@coder Hola desde Discord",
            external_message_id="dc-msg-1",
        )
        assert status_dc_msg == "dispatched:1"

        ok_dc_appr, msg_dc_appr = await bridge_dc.handle_approval_button(
            "dc-user-1", f"appr:reject:{appr_dc_id}"
        )
        assert ok_dc_appr is True
        assert "rechazada" in msg_dc_appr.lower()


def test_channels_api_crud_validation_and_token_tests(tmp_path: Path) -> None:
    app = _make_app(tmp_path)

    def mock_channel_api(request: httpx.Request) -> httpx.Response:
        if "api.telegram.org" in str(request.url) and request.url.path.endswith("/getMe"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {"id": 42, "username": "ade_tg_bot", "first_name": "ADE"},
                },
            )
        if "discord.com" in str(request.url) and request.url.path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "9901", "username": "ade_dc_bot"})
        return httpx.Response(404)

    app.state.channel_http_transport = httpx.MockTransport(mock_channel_api)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Channels API"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Sala TG", "agent_ids": [ag["id"]]},
        ).json()

        tg_secret = client.post(
            f"/api/v1/projects/{pid}/secrets",
            json={"name": "tg_token", "kind": "api_key", "value": "123:ABC"},
        ).json()
        dc_secret = client.post(
            f"/api/v1/projects/{pid}/secrets",
            json={"name": "dc_token", "kind": "api_key", "value": "discord-secret"},
        ).json()

        # Fail-closed: no permite habilitar sin allowlist
        bad_put = client.put(
            "/api/v1/channels/bridges/telegram",
            json={
                "is_enabled": True,
                "bot_token_credential_id": tg_secret["id"],
                "allowed_external_user_ids_json": [],
                "default_project_id": pid,
                "default_conversation_id": conv["id"],
            },
        )
        assert bad_put.status_code == 422

        # Habilitar con allowlist válido
        ok_tg = client.put(
            "/api/v1/channels/bridges/telegram",
            json={
                "is_enabled": True,
                "bot_token_credential_id": tg_secret["id"],
                "allowed_external_user_ids_json": ["111222"],
                "default_project_id": pid,
                "default_conversation_id": conv["id"],
                "notify_approvals": True,
            },
        )
        assert ok_tg.status_code == 200
        assert ok_tg.json()["is_enabled"] is True

        ok_dc = client.put(
            "/api/v1/channels/bridges/discord",
            json={
                "is_enabled": True,
                "bot_token_credential_id": dc_secret["id"],
                "allowed_external_user_ids_json": ["999888"],
                "default_project_id": pid,
                "default_conversation_id": conv["id"],
                "notify_approvals": True,
            },
        )
        assert ok_dc.status_code == 200

        # Test de conexión TG & Discord con MockTransport
        tg_test = client.post("/api/v1/channels/bridges/telegram/test")
        assert tg_test.status_code == 200
        assert tg_test.json()["username"] == "ade_tg_bot"

        dc_test = client.post("/api/v1/channels/bridges/discord/test")
        assert dc_test.status_code == 200
        assert dc_test.json()["username"] == "ade_dc_bot"

        # Bindings CRUD
        bind_res = client.post(
            "/api/v1/channels/bindings",
            json={
                "platform": "telegram",
                "external_chat_id": "-100555",
                "external_label": "Grupo Dev",
                "project_id": pid,
                "conversation_id": conv["id"],
            },
        )
        assert bind_res.status_code == 201
        binding_id = bind_res.json()["id"]

        listed = client.get("/api/v1/channels/bindings").json()
        assert len(listed) == 1
        assert listed[0]["external_chat_id"] == "-100555"

        del_res = client.delete(f"/api/v1/channels/bindings/{binding_id}")
        assert del_res.status_code == 204
        assert client.get("/api/v1/channels/bindings").json() == []
