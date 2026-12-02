from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.enums import RunStatus
from app.infrastructure.db.models import AgentProfile, AgentRun
from app.main import create_app
from app.runtime.context_builder import build_agent_context
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "attachments_browser.db"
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
async def test_upload_attachments_and_browser_live_state(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKEPNG").decode("ascii")
    called_tools: list[str] = []

    def _mock_mcp(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body.get("method")
        if method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {
                        "tools": [
                            {"name": "browser_snapshot"},
                            {"name": "browser_take_screenshot"},
                            {"name": "browser_close"},
                        ]
                    },
                },
            )
        if method == "tools/call":
            tname = (body.get("params") or {}).get("name")
            called_tools.append(str(tname))
            if tname == "browser_snapshot":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body.get("id"),
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": (
                                        "Page URL: https://ejemplo.dev/app\n"
                                        "Page Title: Demo App\n"
                                        "- heading 'Hola'"
                                    ),
                                }
                            ]
                        },
                    },
                )
            if tname == "browser_take_screenshot":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body.get("id"),
                        "result": {
                            "content": [{"type": "image", "data": png_b64, "mimeType": "image/png"}]
                        },
                    },
                )
            if tname == "browser_close":
                return httpx.Response(
                    200,
                    json={"jsonrpc": "2.0", "id": body.get("id"), "result": {"content": []}},
                )
        return httpx.Response(404)

    app.state.mcp_http_transport = httpx.MockTransport(_mock_mcp)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Adjuntos y Browser"}).json()["id"]
        agent = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "monitor", "name": "Monitor"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat", "agent_ids": [agent["id"]]},
        ).json()

        # 1. Subir archivo con nombre peligroso -> se sanitiza y guarda dentro de uploads/
        up_res = client.post(
            f"/api/v1/projects/{pid}/files/upload",
            data={"conversation_id": "../" + conv["id"]},
            files={"file": ("../../secreto log.txt", b"linea 1\nlinea 2", "text/plain")},
        )
        assert up_res.status_code == 201
        up = up_res.json()
        assert up["path"].startswith("uploads/")
        assert ".." not in up["path"]
        assert (tmp_path / "sandbox" / up["path"]).exists()

        # Rechazar archivo > 15 MB
        big_res = client.post(
            f"/api/v1/projects/{pid}/files/upload",
            files={
                "file": ("huge.bin", b"a" * (15 * 1024 * 1024 + 10), "application/octet-stream")
            },
        )
        assert big_res.status_code == 413

        # 2. Enviar mensaje con adjunto y verificar que entra en `build_agent_context`
        msg_res = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv['id']}/messages",
            json={
                "content": "Analizá este log.",
                "attachments": [
                    {
                        "path": up["path"],
                        "name": up["name"],
                        "size_bytes": up["size_bytes"],
                        "mime_type": "text/plain",
                    }
                ],
            },
        )
        assert msg_res.status_code == 201
        assert msg_res.json()["message"]["metadata_json"]["attachments"][0]["path"] == up["path"]

        async with app.state.session_factory() as session:
            ag_row = await session.get(AgentProfile, agent["id"])
            assert ag_row is not None
            run = AgentRun(
                project_id=pid,
                agent_id=agent["id"],
                conversation_id=conv["id"],
                status=RunStatus.QUEUED.value,
                trigger_type="user_message",
            )
            built = await build_agent_context(
                session, agent=ag_row, run=run, settings=app.state.settings
            )
            blob = json.dumps(built.messages, ensure_ascii=False)
            assert up["path"] in blob
            assert "Archivos adjuntos en sandbox" in blob

        # 3. Live Browser State & Reset sobre Playwright MCP
        no_mcp = client.get(f"/api/v1/projects/{pid}/browser/state")
        assert no_mcp.status_code == 200
        assert no_mcp.json()["connected"] is False

        mcp_res = client.post(
            f"/api/v1/projects/{pid}/mcp-servers",
            json={
                "name": "playwright",
                "transport": "streamable_http",
                "url": "http://playwright-mcp:8931/mcp",
            },
        )
        assert mcp_res.status_code == 201

        st_res = client.get(f"/api/v1/projects/{pid}/browser/state")
        assert st_res.status_code == 200
        st = st_res.json()
        assert st["connected"] is True
        assert st["url"] == "https://ejemplo.dev/app"
        assert st["title"] == "Demo App"
        assert st["screenshot_base64"] == png_b64

        rst_res = client.post(f"/api/v1/projects/{pid}/browser/reset")
        assert rst_res.status_code == 200
        assert rst_res.json()["ok"] is True
        assert "browser_close" in called_tools
