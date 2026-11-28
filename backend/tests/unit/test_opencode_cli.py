from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliAdapter,
    OpenCodeCliResult,
    OpenCodeToolEvent,
    build_opencode_config_content,
    compact_cli_output,
    extract_session_id,
    extract_text_delta,
    extract_tool_event,
    extract_usage,
    parse_opencode_json_event,
)
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once

TEST_MASTER_KEY = "o7G4c3m8r2Q5x9V1b6N0k3L7p4T8w2Z5j1H6d9F0a4E="


def test_opencode_config_and_jsonl_event_parsers() -> None:
    cfg_raw, model_ref = build_opencode_config_content(
        provider_name="OpenCode Go",
        base_url="https://opencode.ai/zen/go/v1",
        api_key="sk-test-123",
        model_id="mimo-v2.6-flash",
        conversation_id="conv-1",
    )
    cfg = json.loads(cfg_raw)
    assert model_ref == "ade/mimo-v2.6-flash"
    assert cfg["provider"]["ade"]["options"]["apiKey"] == "sk-test-123"
    assert cfg["provider"]["ade"]["options"]["headers"]["x-opencode-session"] == "ade-conv-1"

    ev_text = parse_opencode_json_event(
        '{"type":"text","sessionID":"ses_123","part":{"text":"Hola mundo"}}'
    )
    assert ev_text is not None
    assert extract_session_id(ev_text) == "ses_123"
    assert extract_text_delta(ev_text) == "Hola mundo"

    ev_tool = parse_opencode_json_event(
        '{"type":"tool_use","part":{"tool":"edit","state":{"status":"completed",'
        '"input":{"path":"a.py"},"output":"ok","time":{"start":100,"end":145}}}}'
    )
    assert ev_tool is not None
    parsed_tool = extract_tool_event(ev_tool)
    assert parsed_tool is not None
    assert parsed_tool.tool_name == "edit"
    assert parsed_tool.duration_ms == 45

    ev_finish = parse_opencode_json_event(
        '{"type":"step_finish","part":{"tokens":{"input":500,"output":80,'
        '"reasoning":20,"cache":{"read":300}}}}'
    )
    assert ev_finish is not None
    assert extract_usage(ev_finish) == (500, 80, 300, 20)


class _FakeOpenCodeCliAdapter(OpenCodeCliAdapter):
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        provider_name: str,
        base_url: str,
        api_key: str | None,
        model_id: str,
        external_session_id: str | None = None,
        conversation_id: str | None = None,
        timeout_seconds: float = 240.0,
        on_text_delta: Any = None,
    ) -> OpenCodeCliResult:
        self.calls.append(
            {
                "prompt": prompt,
                "cwd": str(cwd),
                "external_session_id": external_session_id,
                "model_id": model_id,
            }
        )
        text = (
            "Primer turno CLI completado."
            if external_session_id is None
            else "Segundo turno resumido con delta."
        )
        if on_text_delta is not None:
            await on_text_delta(text)
        return OpenCodeCliResult(
            content=text,
            external_session_id=external_session_id or "ses_native_001",
            input_tokens=400,
            output_tokens=50,
            cached_input_tokens=250,
            ttft_ms=120,
            tool_events=[
                OpenCodeToolEvent(
                    tool_name="read",
                    status="completed",
                    arguments={"file": "app.py"},
                    duration_ms=8,
                )
            ],
            model_id=model_id,
        )


async def test_opencode_cli_persistent_session_and_reset(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_sessions.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    app = create_app(settings_override=settings)
    fake_cli = _FakeOpenCodeCliAdapter()
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        opencode_cli_adapter=fake_cli,
        realtime_bus=app.state.realtime_bus,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "CLI Team"}).json()["id"]
        prov_id = client.post(
            f"/api/v1/projects/{pid}/providers",
            json={
                "name": "OpenCode CLI",
                "provider_type": "opencode_cli",
                "base_url": "https://opencode.ai/zen/go/v1",
            },
        ).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "coder",
                "name": "Coder",
                "provider_connection_id": prov_id,
                "model_id": "mimo-v2.6-flash",
            },
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "CLI Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        # Turno 1: crea sesión nueva `ses_native_001`
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Creá el módulo auth"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-cli-1"
        )
        assert len(fake_cli.calls) == 1
        assert fake_cli.calls[0]["external_session_id"] is None

        sessions = client.get(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/cli-sessions"
        ).json()
        assert len(sessions) == 1
        assert sessions[0]["external_session_id"] == "ses_native_001"
        assert sessions[0]["through_sequence"] >= 2

        # Turno 2: reanuda `ses_native_001` mandando SOLO el delta nuevo
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Ahora agregá tests de auth"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-cli-2"
        )
        assert len(fake_cli.calls) == 2
        assert fake_cli.calls[1]["external_session_id"] == "ses_native_001"
        assert "Ahora agregá tests de auth" in fake_cli.calls[1]["prompt"]
        assert "Creá el módulo auth" not in fake_cli.calls[1]["prompt"]

        # Reset de sesión CLI
        del_res = client.delete(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/cli-sessions/{agent_id}"
        )
        assert del_res.status_code == 204
        assert (
            client.get(f"/api/v1/projects/{pid}/conversations/{conv_id}/cli-sessions").json() == []
        )


def test_compact_cli_output_shrinks_large_diffs_and_long_stdout() -> None:
    huge_diff = "\n".join(f"+ linea_codigo_{i} = 'valor_largo_{i}'" for i in range(180))
    text = f"Resumen breve del cambio:\n```diff\n{huge_diff}\n```\nListo para revisar."
    compacted = compact_cli_output(text, max_chars=4000, max_block_chars=600)
    assert "Resumen breve del cambio:" in compacted
    assert "Listo para revisar." in compacted
    assert "omitidas para ahorrar contexto" in compacted
    assert len(compacted) < len(text)

    giant_plain = "A" * 10000
    trimmed = compact_cli_output(giant_plain, max_chars=2000, max_block_chars=600)
    assert "caracteres omitidos para ahorrar contexto" in trimmed
    assert len(trimmed) < 2200
