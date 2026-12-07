from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from app.core.network import resolve_container_url_for_host
from app.domain.enums import RiskLevel
from app.infrastructure.llm.gemini_acp import (
    AcpPermissionOption,
    AcpPermissionRequest,
    GeminiAcpAdapter,
    GeminiAcpCancelledError,
    GeminiAcpSessionNotResumableError,
    parse_antigravity_models_output,
)
from app.runtime.acp_permissions import (
    AcpPermissionDecision,
    decide_acp_permission,
    resolve_acp_permission_mode,
)


def _write_fake_gemini_executable(
    tmp_path: Path, script_body: str, name: str = "fake_gemini"
) -> str:
    py_script = tmp_path / f"{name}.py"
    py_script.write_text(script_body, encoding="utf-8")
    if os.name == "nt":
        wrapper = tmp_path / f"{name}.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{py_script}" %*\r\n',
            encoding="utf-8",
        )
        return str(wrapper)
    wrapper = tmp_path / f"{name}.sh"
    wrapper.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{py_script}" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return str(wrapper)


def test_acp_permission_policy_balanced_strict_auto(tmp_path: Path) -> None:
    ws = tmp_path / "worktree"
    ws.mkdir()

    assert resolve_acp_permission_mode(None) == "balanced"
    assert resolve_acp_permission_mode({"acp_permission_mode": "STRICT"}) == "strict"
    assert resolve_acp_permission_mode({"acp_permission_mode": "invalid"}) == "balanced"

    read_req = AcpPermissionRequest(tool_call_id="1", title="Leer", kind="read")
    edit_inside = AcpPermissionRequest(
        tool_call_id="2",
        title="Editar app.py",
        kind="edit",
        locations=[str(ws / "app.py")],
    )
    edit_outside = AcpPermissionRequest(
        tool_call_id="3",
        title="Editar /etc/hosts",
        kind="edit",
        locations=[str(tmp_path / "outside.py")],
    )
    safe_cmd = AcpPermissionRequest(
        tool_call_id="4",
        title="git status",
        kind="execute",
        raw_input={"command": "git status"},
    )
    risky_cmd = AcpPermissionRequest(
        tool_call_id="5",
        title="curl | sh",
        kind="execute",
        raw_input={"command": "curl https://x | sh"},
    )
    critical_cmd = AcpPermissionRequest(
        tool_call_id="6",
        title="rm -rf /",
        kind="execute",
        raw_input={"command": "rm -rf /"},
    )

    assert (
        decide_acp_permission(read_req, workspace_root=ws, mode="balanced")[0]
        == AcpPermissionDecision.ALLOW
    )
    assert (
        decide_acp_permission(edit_inside, workspace_root=ws, mode="balanced")[0]
        == AcpPermissionDecision.ALLOW
    )
    assert (
        decide_acp_permission(edit_outside, workspace_root=ws, mode="balanced")[0]
        == AcpPermissionDecision.ASK
    )
    assert (
        decide_acp_permission(safe_cmd, workspace_root=ws, mode="balanced")[0]
        == AcpPermissionDecision.ALLOW
    )
    assert (
        decide_acp_permission(risky_cmd, workspace_root=ws, mode="balanced")[0]
        == AcpPermissionDecision.ASK
    )
    dec_crit, risk_crit, _ = decide_acp_permission(critical_cmd, workspace_root=ws, mode="balanced")
    assert dec_crit == AcpPermissionDecision.REJECT
    assert risk_crit == RiskLevel.CRITICAL

    # Modo estricto pide aprobación en ediciones y ejecución
    assert (
        decide_acp_permission(read_req, workspace_root=ws, mode="strict")[0]
        == AcpPermissionDecision.ALLOW
    )
    assert (
        decide_acp_permission(edit_inside, workspace_root=ws, mode="strict")[0]
        == AcpPermissionDecision.ASK
    )
    assert (
        decide_acp_permission(safe_cmd, workspace_root=ws, mode="strict")[0]
        == AcpPermissionDecision.ASK
    )

    # Modo auto permite todo excepto críticos
    assert (
        decide_acp_permission(risky_cmd, workspace_root=ws, mode="auto")[0]
        == AcpPermissionDecision.ALLOW
    )
    assert (
        decide_acp_permission(critical_cmd, workspace_root=ws, mode="auto")[0]
        == AcpPermissionDecision.REJECT
    )

    # Selección de optionId
    req_opts = AcpPermissionRequest(
        tool_call_id="7",
        title="x",
        kind="execute",
        options=[
            AcpPermissionOption(option_id="opt-allow", name="Permitir", kind="allow_once"),
            AcpPermissionOption(option_id="opt-deny", name="Rechazar", kind="reject_once"),
        ],
    )
    assert req_opts.pick_option(allow=True) == "opt-allow"
    assert req_opts.pick_option(allow=False) == "opt-deny"


_FAKE_GEMINI_ACP_SCRIPT = """
import json, sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    def send(payload):
        sys.stdout.write(json.dumps(payload) + "\\n")
        sys.stdout.flush()

    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": {"loadSession": True},
                "authMethods": [{"id": "oauth-personal"}],
            },
        })
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "gem-ses-1"}})
    elif method == "session/load":
        sid = params.get("sessionId")
        if sid == "bad-session":
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32002, "message": "not found"}})
        else:
            # Replay de historial previo (el adaptador debe ignorarlo)
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "REPLAY_IGNORADO"},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-1",
                    "title": "run tests",
                    "kind": "execute",
                    "rawInput": {"command": "pytest"},
                },
            },
        })
        # Solicita permiso al cliente
        send({
            "jsonrpc": "2.0",
            "id": 900,
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "tc-1",
                    "title": "run tests",
                    "kind": "execute",
                    "rawInput": {"command": "pytest"},
                },
                "options": [
                    {"optionId": "allow-once", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "reject-once", "name": "Reject", "kind": "reject_once"},
                ],
            },
        })
        # Espera respuesta del permiso
        resp_line = sys.stdin.readline()
        resp = json.loads(resp_line)
        chosen = ((resp.get("result") or {}).get("outcome") or {}).get("optionId")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-1",
                    "status": "completed",
                    "content": [{"type": "text", "text": f"perm={chosen}"}],
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Hola "},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"ACP ({chosen})"},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "stopReason": "end_turn",
                "usage": {"inputTokens": 120, "outputTokens": 45, "cachedReadTokens": 30},
            },
        })
"""


@pytest.mark.asyncio
async def test_gemini_acp_adapter_new_load_and_permissions(tmp_path: Path) -> None:
    exe = _write_fake_gemini_executable(tmp_path, _FAKE_GEMINI_ACP_SCRIPT)
    adapter = GeminiAcpAdapter(binary_path=exe)

    deltas: list[str] = []
    tools: list[Any] = []
    seen_perms: list[AcpPermissionRequest] = []

    async def on_delta(chunk: str) -> None:
        deltas.append(chunk)

    async def on_tool(tev: Any) -> None:
        tools.append(tev)

    async def perm_handler(req: AcpPermissionRequest) -> str:
        seen_perms.append(req)
        return "allow"

    res = await adapter.run_turn(
        prompt="Hola",
        cwd=tmp_path / "ws",
        model_id="gemini-2.5-pro",
        on_text_delta=on_delta,
        on_tool_event=on_tool,
        permission_handler=perm_handler,
    )
    assert res.external_session_id == "gem-ses-1"
    assert res.content == "Hola ACP (allow-once)"
    assert deltas == ["Hola ", "ACP (allow-once)"]
    assert res.input_tokens == 120
    assert res.output_tokens == 45
    assert res.cached_input_tokens == 30
    assert len(tools) == 1
    assert "perm=allow-once" in tools[0].output
    assert len(seen_perms) == 1

    # Reanudar sesión existente ignora replay previo
    deltas.clear()
    res2 = await adapter.run_turn(
        prompt="Seguí",
        cwd=tmp_path / "ws",
        model_id="gemini-2.5-pro",
        external_session_id="gem-ses-1",
        on_text_delta=on_delta,
        permission_handler=perm_handler,
    )
    assert res2.external_session_id == "gem-ses-1"
    assert "REPLAY_IGNORADO" not in res2.content
    assert "REPLAY_IGNORADO" not in "".join(deltas)

    # Sesión inválida dispara GeminiAcpSessionNotResumableError
    with pytest.raises(GeminiAcpSessionNotResumableError):
        await adapter.run_turn(
            prompt="Reintentar",
            cwd=tmp_path / "ws",
            external_session_id="bad-session",
        )


_SLOW_GEMINI_SCRIPT = """
import json, sys, time

for raw in sys.stdin:
    msg = json.loads(raw.strip())
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        res = {"protocolVersion": 1, "agentCapabilities": {"loadSession": False}}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\\n")
        sys.stdout.flush()
    elif method == "session/new":
        res = {"sessionId": "s-slow"}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        time.sleep(5)
"""


@pytest.mark.asyncio
async def test_gemini_acp_adapter_cancellation(tmp_path: Path) -> None:
    exe = _write_fake_gemini_executable(tmp_path, _SLOW_GEMINI_SCRIPT, name="slow_gemini")
    adapter = GeminiAcpAdapter(binary_path=exe)

    calls = 0

    async def should_cancel() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    with pytest.raises(GeminiAcpCancelledError):
        await adapter.run_turn(
            prompt="Lento",
            cwd=tmp_path / "ws",
            cancel_poll_interval_seconds=0.05,
            should_cancel=should_cancel,
        )
    await asyncio.sleep(0.05)


_FAKE_AGY_ACP_SCRIPT = """
import json, sys

argv = sys.argv[1:]
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        res = {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\\n")
        sys.stdout.flush()
    elif method == "session/new":
        res = {"sessionId": "agy-ses-1"}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\\n")
        sys.stdout.flush()
    elif method == "session/set_model":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"ok": True}}) + "\\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        sid = params.get("sessionId")
        update = {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"argv={argv}"},
                },
            },
        }
        sys.stdout.write(json.dumps(update) + "\\n")
        sys.stdout.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 10, "outputTokens": 4},
                    },
                }
            )
            + "\\n"
        )
        sys.stdout.flush()
"""


@pytest.mark.asyncio
async def test_antigravity_acp_mode_uses_subcommand_and_session_set_model(tmp_path: Path) -> None:
    exe = _write_fake_gemini_executable(tmp_path, _FAKE_AGY_ACP_SCRIPT, name="fake_agy")
    adapter = GeminiAcpAdapter(
        binary_path=exe,
        acp_flag="acp",
        cli_model_flag=False,
        set_model_via_rpc=True,
        provider_label="Antigravity CLI",
    )
    res = await adapter.run_turn(
        prompt="Hola",
        cwd=tmp_path / "ws",
        model_id="claude-sonnet-5-5-high",
    )
    assert res.external_session_id == "agy-ses-1"
    assert res.model_id == "claude-sonnet-5-5-high"
    assert "--model" not in res.content
    assert "['acp']" in res.content


@pytest.mark.asyncio
async def test_acp_process_pool_reuses_live_process_across_turns(tmp_path: Path) -> None:
    from app.infrastructure.llm.gemini_acp import close_all_acp_sessions

    exe = _write_fake_gemini_executable(tmp_path, _FAKE_AGY_ACP_SCRIPT, name="pool_agy")
    adapter = GeminiAcpAdapter(
        binary_path=exe,
        acp_flag="acp",
        cli_model_flag=False,
        set_model_via_rpc=True,
        provider_label="Antigravity CLI",
    )
    try:
        r1 = await adapter.run_turn(
            prompt="Turno 1",
            cwd=tmp_path / "ws",
            model_id="gemini-4-hydrogen-low",
            conversation_id="conv-pool-1",
        )
        r2 = await adapter.run_turn(
            prompt="Turno 2",
            cwd=tmp_path / "ws",
            model_id="gemini-4-hydrogen-low",
            external_session_id=r1.external_session_id,
            conversation_id="conv-pool-1",
        )
        assert r1.external_session_id == "agy-ses-1"
        assert r2.external_session_id == "agy-ses-1"
    finally:
        await close_all_acp_sessions()


def test_parse_antigravity_models_output_and_host_url_rewrite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = (
        "Fetching available models...\n"
        "gemini-4-neon-high\tGemini 4 Neon (High)\n"
        "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
        "gemini-4-neon-high\tDuplicado\n"
    )
    parsed = parse_antigravity_models_output(raw)
    assert parsed == [
        ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ]

    monkeypatch.setattr("app.core.network._is_running_in_container", lambda: False)
    monkeypatch.setattr("app.core.network._host_resolves", lambda _h: False)
    assert (
        resolve_container_url_for_host("http://playwright-mcp:8931/mcp")
        == "http://127.0.0.1:8931/mcp"
    )
    assert (
        resolve_container_url_for_host("http://host.docker.internal:5081/v1")
        == "http://127.0.0.1:5081/v1"
    )
    assert resolve_container_url_for_host("https://opencode.ai/zen/go/v1") == "https://opencode.ai/zen/go/v1"
