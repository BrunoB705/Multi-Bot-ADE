from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import PermissionPolicy, ToolExecutionStatus
from app.main import create_app
from app.tools.gateway import ToolGateway
from app.tools.mcp_bridge import McpStdioBridge, validate_stdio_command
from tests.helpers import TEST_MASTER_KEY

_MINI_MCP_SERVER_CODE = """
import json, os, sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    req_id = msg.get("id")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mini-stdio", "version": "0.1"},
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "ping",
                        "description": "Devuelve texto, secreto env y verifica aislamiento ADE_",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}},
                            "required": ["text"],
                        },
                    }
                ]
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        ade_leaks = [k for k in os.environ if k.startswith("ADE_")]
        secret = os.environ.get("DEMO_MCP_SECRET", "")
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": f"pong:{args.get('text', '')}|secret={secret}|ade={len(ade_leaks)}",
                    }
                ]
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
"""


def test_validate_stdio_command_rejects_disallowed_binaries() -> None:
    assert validate_stdio_command("npx", {"npx", "uvx", "python"}) == "npx"
    assert validate_stdio_command("/usr/bin/python3", {"python", "python3"}) == "/usr/bin/python3"
    for bad in ("bash", "cmd.exe", "sh", "rm", "curl", "python\nwhoami", ""):
        with pytest.raises(PermissionError):
            validate_stdio_command(bad, {"npx", "uvx", "python", "python3"})


@pytest.mark.asyncio
async def test_mcp_stdio_bridge_roundtrip_and_env_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADE_SECRET_LEAK_TEST", "should-never-reach-mcp-child")
    script = tmp_path / "mini_mcp.py"
    script.write_text(_MINI_MCP_SERVER_CODE, encoding="utf-8")

    bridge = McpStdioBridge(
        command=sys.executable,
        args=[str(script)],
        env={"DEMO_MCP_SECRET": "tok_demo_stdio_123"},
        allowed_binaries={Path(sys.executable).stem.lower(), "python", "python3"},
        timeout_seconds=10.0,
    )
    try:
        tools = await bridge.list_tools()
        assert len(tools) == 1
        assert tools[0]["name"] == "ping"
        res = await bridge.call_tool("ping", {"text": "hola"})
        txt = res["content"][0]["text"]
        assert "pong:hola|secret=tok_demo_stdio_123|ade=0" == txt
    finally:
        await bridge.aclose()


@pytest.mark.asyncio
async def test_mcp_stdio_api_discovery_and_gateway_secret_redaction(tmp_path: Path) -> None:
    script = tmp_path / "mini_mcp_api.py"
    script.write_text(_MINI_MCP_SERVER_CODE, encoding="utf-8")

    exe_stem = Path(sys.executable).stem.lower()
    db_file = tmp_path / "mcp_stdio.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        mcp_stdio_allowed_binaries=f"npx,uvx,node,python,python3,{exe_stem}",
        sandbox_root=tmp_path / "sandbox",
    )
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "MCP Stdio"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "ops", "name": "Ops"},
        ).json()
        sec = client.post(
            f"/api/v1/projects/{pid}/secrets",
            json={"name": "mcp_demo_tok", "value": "super_stdio_secret_987"},
        ).json()

        # Rechazar binario no permitido
        bad_res = client.post(
            f"/api/v1/projects/{pid}/mcp-servers",
            json={
                "name": "bad",
                "transport": "stdio",
                "command": "bash",
                "args_json": ["-c", "id"],
            },
        )
        assert bad_res.status_code == 400

        # Crear MCP stdio válido con referencia al secreto del Vault
        srv_res = client.post(
            f"/api/v1/projects/{pid}/mcp-servers",
            json={
                "name": "ministdio",
                "transport": "stdio",
                "command": sys.executable,
                "args_json": [str(script)],
                "env_secret_refs_json": {"DEMO_MCP_SECRET": sec["id"]},
            },
        )
        assert srv_res.status_code == 201
        srv = srv_res.json()
        assert srv["transport"] == "stdio"

        # Descubrimiento de herramientas vía endpoint
        tools_res = client.get(f"/api/v1/projects/{pid}/mcp-servers/{srv['id']}/tools")
        assert tools_res.status_code == 200
        tools = tools_res.json()
        assert tools[0]["full_name"] == "mcp:ministdio.ping"

        # Dar permiso allow_auto y ejecutar a través de ToolGateway
        assert (
            client.put(
                f"/api/v1/projects/{pid}/agents/{ag['id']}/permissions",
                json={
                    "tool_name": "mcp:ministdio",
                    "action_name": "ping",
                    "policy": PermissionPolicy.ALLOW_AUTO.value,
                },
            ).status_code
            == 200
        )

        # Crear un run para auditar ToolExecution
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Stdio", "agent_ids": [ag["id"]]},
        ).json()

        from app.infrastructure.db.models import AgentRun

        gw = ToolGateway(settings, secret_vault=SecretVault(TEST_MASTER_KEY))
        try:
            async with app.state.session_factory() as session:
                run = AgentRun(
                    project_id=pid,
                    agent_id=ag["id"],
                    conversation_id=conv["id"],
                    status="running",
                )
                session.add(run)
                await session.flush()
                exec_res = await gw.execute(
                    session,
                    project_id=pid,
                    agent_id=ag["id"],
                    run_id=run.id,
                    step_index=0,
                    tool_call_id="call_stdio_1",
                    full_tool_name="mcp:ministdio.ping",
                    arguments={"text": "test_gw"},
                )
                await session.commit()

            assert exec_res.status == ToolExecutionStatus.SUCCEEDED
            assert "pong:test_gw" in exec_res.output_text
            # El secreto resuelto debe quedar redactado por SecretRedactor
            assert "super_stdio_secret_987" not in exec_res.output_text
            assert "[REDACTED]" in exec_res.output_text
        finally:
            await gw.aclose()
