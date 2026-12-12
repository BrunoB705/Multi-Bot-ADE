from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.infrastructure.llm.claude_code_cli import (
    ClaudeCodeCliAdapter,
    parse_claude_stream_line,
)
from app.infrastructure.llm.codex_cli import CodexCliAdapter, parse_codex_stream_line
from app.infrastructure.llm.opencode_cli import OpenCodeCliCancelledError, OpenCodeToolEvent
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _write_fake_cli(tmp_path: Path, script_body: str, name: str) -> str:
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


def test_claude_and_codex_stream_line_parsers() -> None:
    assert parse_claude_stream_line("") is None
    assert parse_claude_stream_line("not json") is None
    assert parse_claude_stream_line('{"type":"assistant","session_id":"s1"}') == {
        "type": "assistant",
        "session_id": "s1",
    }

    assert parse_codex_stream_line("") is None
    assert parse_codex_stream_line("   ") is None
    assert parse_codex_stream_line('{"type":"thread.started","thread_id":"th-1"}') == {
        "type": "thread.started",
        "thread_id": "th-1",
    }


@pytest.mark.asyncio
async def test_claude_code_cli_adapter_streaming_tools_and_resume(tmp_path: Path) -> None:
    args_log = tmp_path / "claude_args.json"
    fake_bin = _write_fake_cli(
        tmp_path,
        f"""
import json, sys
Path = __import__('pathlib').Path
log_file = Path({json.dumps(str(args_log))})
history = json.loads(log_file.read_text(encoding='utf-8')) if log_file.exists() else []
history.append(sys.argv[1:])
log_file.write_text(json.dumps(history), encoding='utf-8')

events = [
    {{"type": "system", "subtype": "init", "session_id": "claude-sess-123"}},
    {{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": "Hola "}}}},
    {{
        "type": "assistant",
        "session_id": "claude-sess-123",
        "message": {{
            "content": [
                {{"type": "tool_use", "name": "Read", "input": {{"path": "README.md"}}}},
                {{"type": "text", "text": "Claude!"}}
            ]
        }}
    }},
    {{
        "type": "result",
        "session_id": "claude-sess-123",
        "usage": {{"input_tokens": 12, "output_tokens": 7, "cache_read_input_tokens": 3}}
    }},
]
for ev in events:
    print(json.dumps(ev), flush=True)
""",
        "fake_claude",
    )

    deltas: list[str] = []
    tools: list[OpenCodeToolEvent] = []

    async def on_delta(chunk: str) -> None:
        deltas.append(chunk)

    async def on_tool(ev: OpenCodeToolEvent) -> None:
        tools.append(ev)

    adapter = ClaudeCodeCliAdapter(binary_path=fake_bin)
    res1 = await adapter.run_turn(
        prompt="Analizá el repo",
        cwd=tmp_path,
        model_id="sonnet",
        on_text_delta=on_delta,
        on_tool_event=on_tool,
    )
    assert res1.external_session_id == "claude-sess-123"
    assert res1.content == "Hola Claude!"
    assert deltas == ["Hola ", "Claude!"]
    assert len(tools) == 1
    assert tools[0].tool_name == "Read"
    assert res1.input_tokens == 12
    assert res1.output_tokens == 7
    assert res1.cached_input_tokens == 3

    await adapter.run_turn(
        prompt="Seguí",
        cwd=tmp_path,
        model_id="sonnet",
        external_session_id="claude-sess-123",
    )
    invocations = json.loads(args_log.read_text(encoding="utf-8"))
    assert len(invocations) == 2
    assert "--resume" in invocations[1]
    assert "claude-sess-123" in invocations[1]


@pytest.mark.asyncio
async def test_codex_cli_adapter_streaming_tools_and_cancel(tmp_path: Path) -> None:
    args_log = tmp_path / "codex_args.json"
    fake_bin = _write_fake_cli(
        tmp_path,
        f"""
import json, sys, time
Path = __import__('pathlib').Path
log_file = Path({json.dumps(str(args_log))})
history = json.loads(log_file.read_text(encoding='utf-8')) if log_file.exists() else []
history.append(sys.argv[1:])
log_file.write_text(json.dumps(history), encoding='utf-8')

if "hang" in sys.argv[-1]:
    print(json.dumps({{"type": "thread.started", "thread_id": "codex-hang"}}), flush=True)
    time.sleep(5)
    sys.exit(0)

events = [
    {{"type": "thread.started", "thread_id": "codex-th-999"}},
    {{
        "type": "item.completed",
        "item": {{
            "type": "command_execution",
            "command": "pytest -q",
            "exit_code": 0,
            "aggregated_output": "1 passed"
        }}
    }},
    {{"type": "item.completed", "item": {{"type": "agent_message", "text": "Listo en Codex."}}}},
    {{
        "type": "turn.completed",
        "usage": {{"input_tokens": 20, "output_tokens": 9, "cached_input_tokens": 4}},
    }},
]
for ev in events:
    print(json.dumps(ev), flush=True)
""",
        "fake_codex",
    )

    deltas: list[str] = []
    tools: list[OpenCodeToolEvent] = []

    async def on_delta(chunk: str) -> None:
        deltas.append(chunk)

    async def on_tool(ev: OpenCodeToolEvent) -> None:
        tools.append(ev)

    adapter = CodexCliAdapter(binary_path=fake_bin)
    res1 = await adapter.run_turn(
        prompt="Corré tests",
        cwd=tmp_path,
        model_id="gpt-5-codex",
        on_text_delta=on_delta,
        on_tool_event=on_tool,
    )
    assert res1.external_session_id == "codex-th-999"
    assert res1.content == "Listo en Codex."
    assert deltas == ["Listo en Codex."]
    assert len(tools) == 1
    assert tools[0].tool_name == "command_execution"
    assert res1.input_tokens == 20
    assert res1.output_tokens == 9
    assert res1.cached_input_tokens == 4

    await adapter.run_turn(
        prompt="Otro turno",
        cwd=tmp_path,
        model_id="gpt-5-codex",
        external_session_id="codex-th-999",
    )
    invocations = json.loads(args_log.read_text(encoding="utf-8"))
    assert invocations[1][:3] == ["exec", "resume", "codex-th-999"]

    checks = 0

    async def cancel_soon() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    with pytest.raises(OpenCodeCliCancelledError):
        await adapter.run_turn(
            prompt="hang",
            cwd=tmp_path,
            model_id="gpt-5-codex",
            cancel_poll_interval_seconds=0.05,
            should_cancel=cancel_soon,
        )
    await asyncio.sleep(0.05)


def test_claude_and_codex_provider_endpoints_and_models(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_providers.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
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
        pid = client.post("/api/v1/projects", json={"name": "CLI Adapters"}).json()["id"]

        claude_res = client.post(
            f"/api/v1/projects/{pid}/providers",
            json={
                "name": "Claude Local",
                "provider_type": "claude_code_cli",
                "base_url": "",
                "credential_id": None,
            },
        )
        assert claude_res.status_code == 201
        claude_prov = claude_res.json()
        assert claude_prov["base_url"] == "cli://claude-code"

        claude_models = client.get(
            f"/api/v1/projects/{pid}/providers/{claude_prov['id']}/models"
        ).json()
        assert any(m["id"] == "sonnet" for m in claude_models)

        codex_res = client.post(
            f"/api/v1/projects/{pid}/providers",
            json={
                "name": "Codex Local",
                "provider_type": "codex_cli",
                "base_url": "",
                "credential_id": None,
            },
        )
        assert codex_res.status_code == 201
        codex_prov = codex_res.json()
        assert codex_prov["base_url"] == "cli://codex"

        codex_models = client.get(
            f"/api/v1/projects/{pid}/providers/{codex_prov['id']}/models"
        ).json()
        assert any(m["id"] == "gpt-5-codex" for m in codex_models)
