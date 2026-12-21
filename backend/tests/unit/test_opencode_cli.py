from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliAdapter,
    OpenCodeCliCancelledError,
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


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "t@local.dev"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Commit inicial"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


def _write_fake_opencode_executable(tmp_path: Path, script_body: str, name: str = "fake_oc") -> str:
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


def test_opencode_config_and_jsonl_event_parsers() -> None:
    cfg_raw, model_ref = build_opencode_config_content(
        provider_name="OpenCode Go",
        base_url="https://opencode.ai/zen/go/v1",
        api_key="sk-test-123",
        model_id="mimo-v2.6-flash",
        conversation_id="conv-1",
        reasoning_effort="LOW",
    )
    cfg = json.loads(cfg_raw)
    assert model_ref == "ade/mimo-v2.6-flash"
    assert cfg["provider"]["ade"]["options"]["apiKey"] == "sk-test-123"
    assert cfg["provider"]["ade"]["options"]["headers"]["x-opencode-session"] == "ade-conv-1"
    model_cfg = cfg["provider"]["ade"]["models"]["mimo-v2.6-flash"]
    assert model_cfg["reasoning"] is True
    assert model_cfg["options"]["reasoningEffort"] == "low"
    assert model_cfg["variants"]["low"]["reasoningEffort"] == "low"

    # También soporta `provider/model` directo sin base_url custom
    direct_raw, direct_ref = build_opencode_config_content(
        provider_name="Direct",
        base_url="",
        api_key="sk-direct",
        model_id="openai/o4-mini",
        reasoning_effort="high",
    )
    direct_cfg = json.loads(direct_raw)
    assert direct_ref == "openai/o4-mini"
    assert direct_cfg["provider"]["openai"]["options"]["apiKey"] == "sk-direct"
    direct_model = direct_cfg["provider"]["openai"]["models"]["o4-mini"]
    assert direct_model["options"]["reasoningEffort"] == "high"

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


async def test_opencode_cli_adapter_passes_variant_streams_tools_and_cancels(
    tmp_path: Path,
) -> None:
    # 1. Verifica --model provider/model#variant, --server, streaming de texto y on_tool_event
    script_ok = r"""
import json, os, sys
argv = sys.argv[1:]
cfg = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT", "{}"))
assert "--variant" not in argv
assert "--attach" not in argv
assert "--model" in argv
idx = argv.index("--model")
assert argv[idx + 1] == "ade/mimo-v2.6-flash#medium"
m_cfg = cfg["provider"]["ade"]["models"]["mimo-v2.6-flash"]
assert m_cfg["options"]["reasoningEffort"] == "medium"

events = [
    {"type": "step_start", "sessionID": "ses_real_1"},
    {"type": "text", "sessionID": "ses_real_1", "part": {"text": "Revisando archivos."}},
    {
        "type": "tool_use",
        "sessionID": "ses_real_1",
        "part": {
            "tool": "edit",
            "state": {
                "status": "completed",
                "input": {"file": "src/App.tsx"},
                "output": "updated",
                "time": {"start": 10, "end": 55},
            },
        },
    },
    {"type": "text", "sessionID": "ses_real_1", "part": {"text": "Refactor completado."}},
    {
        "type": "step_finish",
        "sessionID": "ses_real_1",
        "part": {
            "tokens": {"input": 120, "output": 35, "reasoning": 10, "cache": {"read": 80}},
        },
    },
]
for ev in events:
    print(json.dumps(ev), flush=True)
"""
    exe_ok = _write_fake_opencode_executable(tmp_path, script_ok, "fake_oc_ok")
    adapter = OpenCodeCliAdapter(binary_path=exe_ok)

    deltas: list[str] = []
    live_tools: list[OpenCodeToolEvent] = []

    async def _on_delta(chunk: str) -> None:
        deltas.append(chunk)

    async def _on_tool(tev: OpenCodeToolEvent) -> None:
        live_tools.append(tev)

    result = await adapter.run_turn(
        prompt="Refactorizá App.tsx",
        cwd=tmp_path / "ws",
        provider_name="OpenCode Go",
        base_url="https://opencode.ai/zen/go/v1",
        api_key="sk-secret",
        model_id="mimo-v2.6-flash",
        conversation_id="conv-abc",
        reasoning_effort="medium",
        on_text_delta=_on_delta,
        on_tool_event=_on_tool,
    )
    assert result.external_session_id == "ses_real_1"
    assert result.content == "Revisando archivos.\n\nRefactor completado."
    assert "".join(deltas) == "Revisando archivos.\n\nRefactor completado."
    assert len(live_tools) == 1
    assert live_tools[0].tool_name == "edit"
    assert live_tools[0].duration_ms == 45
    assert (
        result.input_tokens,
        result.output_tokens,
        result.cached_input_tokens,
        result.reasoning_tokens,
    ) == (120, 35, 80, 10)

    # 2. Verifica cancelación cooperativa inmediata matando el subproceso
    script_slow = r"""
import json, time
print(json.dumps({"type": "step_start", "sessionID": "ses_slow"}), flush=True)
ev = {"type": "text", "sessionID": "ses_slow", "part": {"text": "Iniciando..."}}
print(json.dumps(ev), flush=True)
time.sleep(30)
"""
    exe_slow = _write_fake_opencode_executable(tmp_path, script_slow, "fake_oc_slow")
    slow_adapter = OpenCodeCliAdapter(binary_path=exe_slow)
    cancel_flag = False

    async def _trigger_cancel() -> None:
        nonlocal cancel_flag
        await asyncio.sleep(0.25)
        cancel_flag = True

    async def _should_cancel() -> bool:
        return cancel_flag

    trigger = asyncio.create_task(_trigger_cancel())
    with pytest.raises(OpenCodeCliCancelledError):
        await slow_adapter.run_turn(
            prompt="Tarea larga",
            cwd=tmp_path / "ws",
            provider_name="OpenCode Go",
            base_url="https://opencode.ai/zen/go/v1",
            api_key="sk-secret",
            model_id="mimo-v2.6-flash",
            cancel_poll_interval_seconds=0.05,
            should_cancel=_should_cancel,
        )
    await trigger


class _FakeOpenCodeCliAdapter(OpenCodeCliAdapter):
    def __init__(self, *, touch_files: bool = False, slow_wait_cancel: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self._touch_files = touch_files
        self._slow_wait_cancel = slow_wait_cancel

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
        reasoning_effort: str | None = None,
        timeout_seconds: float = 900.0,
        cancel_poll_interval_seconds: float = 0.4,
        should_cancel: Any = None,
        on_text_delta: Any = None,
        on_tool_event: Any = None,
    ) -> OpenCodeCliResult:
        self.calls.append(
            {
                "prompt": prompt,
                "cwd": str(cwd),
                "external_session_id": external_session_id,
                "model_id": model_id,
                "reasoning_effort": reasoning_effort,
                "api_key": api_key,
            }
        )
        tool_ev = OpenCodeToolEvent(
            tool_name="edit" if self._touch_files else "read",
            status="completed",
            arguments={"file": "README.md", "token": "sk-should-redact"},
            output="ok",
            duration_ms=12,
        )
        if on_tool_event is not None:
            await on_tool_event(tool_ev)

        if self._slow_wait_cancel:
            for _ in range(40):
                if should_cancel is not None and await should_cancel():
                    raise OpenCodeCliCancelledError("Cancelado por test")
                await asyncio.sleep(0.05)

        if self._touch_files:
            (cwd / "README.md").write_text(
                "# Demo Repo\nActualizado por OpenCode CLI\n", encoding="utf-8"
            )
            (cwd / "nuevo_componente.tsx").write_text(
                "export function Nuevo() {\n  return <div>OK</div>;\n}\n",
                encoding="utf-8",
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
            tool_events=[tool_ev],
            model_id=model_id,
        )


async def test_opencode_cli_persistent_session_reasoning_auto_worktree_diff_and_models(
    tmp_path: Path,
) -> None:
    sandbox_dir = tmp_path / "sandbox"
    repo_dir = sandbox_dir / "demo_repo"
    _init_git_repo(repo_dir)

    db_file = tmp_path / "cli_sessions.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
    )
    app = create_app(settings_override=settings)
    app.state.provider_http_transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "data": [
                    {"id": "mimo-v2.6-flash", "owned_by": "opencode"},
                    {"id": "deepseek-v4.1-flash", "owned_by": "opencode"},
                ]
            },
        )
    )
    fake_cli = _FakeOpenCodeCliAdapter(touch_files=True)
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

        # Secreto global + proveedor opencode_cli + listado /models
        sec_id = client.post(
            f"/api/v1/projects/{pid}/secrets",
            json={"name": "opencode_go_global", "kind": "api_key", "value": "sk-global-xyz"},
        ).json()["id"]
        prov_id = client.post(
            f"/api/v1/projects/{pid}/providers",
            json={
                "name": "OpenCode CLI Go",
                "provider_type": "opencode_cli",
                "base_url": "https://opencode.ai/zen/go/v1",
                "credential_id": sec_id,
            },
        ).json()["id"]
        models_res = client.get(f"/api/v1/projects/{pid}/providers/{prov_id}/models")
        assert models_res.status_code == 200
        assert [m["id"] for m in models_res.json()] == ["deepseek-v4.1-flash", "mimo-v2.6-flash"]

        # Anclar repo Git local
        attach_res = client.post(
            f"/api/v1/projects/{pid}/git/attach",
            json={"local_relative_path": "demo_repo", "default_branch": "main"},
        )
        assert attach_res.status_code == 200

        # Crear agente @frontend con opencode_cli y reasoning_effort="low":
        # debe crear su AgentWorktree automáticamente
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "frontend",
                "name": "Frontend",
                "provider_connection_id": prov_id,
                "model_id": "mimo-v2.6-flash",
                "config_json": {"reasoning_effort": "low"},
            },
        ).json()["id"]

        # También probar que asignar opencode_cli vía PATCH a @coder crea worktree automáticamente
        coder_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder", "model_id": "mock-default"},
        ).json()["id"]
        patch_res = client.patch(
            f"/api/v1/projects/{pid}/agents/{coder_id}",
            json={"provider_connection_id": prov_id, "model_id": "deepseek-v4.1-flash"},
        )
        assert patch_res.status_code == 200

        wts = client.get(f"/api/v1/projects/{pid}/git/worktrees").json()
        wt_slugs = {w["agent_slug"] for w in wts if w["status"] == "active"}
        assert {"frontend", "coder"}.issubset(wt_slugs)
        frontend_wt = next(w for w in wts if w["agent_slug"] == "frontend")

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "CLI Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        # Turno 1: crea sesión nueva `ses_native_001` dentro del AgentWorktree de @frontend
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Creá nuevo_componente.tsx y actualizá README"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-cli-1"
        )
        assert len(fake_cli.calls) == 1
        assert fake_cli.calls[0]["external_session_id"] is None
        assert fake_cli.calls[0]["reasoning_effort"] == "low"
        assert fake_cli.calls[0]["api_key"] == "sk-global-xyz"
        expected_wt = Path(frontend_wt["worktree_path"]).resolve()
        assert Path(fake_cli.calls[0]["cwd"]).resolve() == expected_wt

        # Verificar Activity (tool_executions registradas en vivo sin duplicados)
        activity = client.get(f"/api/v1/projects/{pid}/activity").json()
        assert len(activity) >= 1
        assert len(activity[0]["tool_executions"]) == 1
        assert activity[0]["tool_executions"][0]["tool"] == "opencode_cli.edit"

        # Verificar Diff del worktree (incluye archivo modificado Y archivo nuevo sin trackear)
        diff_res = client.get(
            f"/api/v1/projects/{pid}/git/worktrees/{frontend_wt['id']}/diff"
        ).json()
        assert diff_res["has_changes"] is True
        assert "README.md" in diff_res["files_changed"]
        assert "nuevo_componente.tsx" in diff_res["files_changed"]
        assert "Actualizado por OpenCode CLI" in diff_res["diff_text"]
        assert "nuevo_componente.tsx" in diff_res["diff_text"]
        assert "export function Nuevo()" in diff_res["diff_text"]
        assert diff_res["change_summary"] is not None
        # La rama main del repo base sigue intacta
        assert not (repo_dir / "nuevo_componente.tsx").exists()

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
        assert fake_cli.calls[1]["reasoning_effort"] == "low"
        assert "Ahora agregá tests de auth" in fake_cli.calls[1]["prompt"]
        assert "Creá nuevo_componente.tsx" not in fake_cli.calls[1]["prompt"]

        # Reset de sesión CLI
        del_res = client.delete(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/cli-sessions/{agent_id}"
        )
        assert del_res.status_code == 204
        assert (
            client.get(f"/api/v1/projects/{pid}/conversations/{conv_id}/cli-sessions").json() == []
        )


async def test_opencode_cli_stop_chain_cancels_running_cli_session(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_cancel.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    app = create_app(settings_override=settings)
    slow_cli = _FakeOpenCodeCliAdapter(slow_wait_cancel=True)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        opencode_cli_adapter=slow_cli,
        realtime_bus=app.state.realtime_bus,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Cancel Team"}).json()["id"]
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
                "slug": "backend",
                "name": "Backend",
                "provider_connection_id": prov_id,
                "model_id": "qwen3.8-flash",
            },
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Cancel Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        post_res = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Refactorizá toda la API"},
        ).json()
        run_id = post_res["enqueued_run_ids"][0]

        worker_task = asyncio.create_task(
            run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="w-cancel-1",
            )
        )
        await asyncio.sleep(0.25)

        stop_res = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/stop-chain"
        )
        assert stop_res.status_code == 200
        assert run_id in stop_res.json()["cancelled_run_ids"]

        assert await worker_task is True

        runs = client.get(f"/api/v1/projects/{pid}/runs").json()
        target_run = next(r for r in runs if r["id"] == run_id)
        assert target_run["status"] == "cancelled"
        # Conserva el tool event parcial ejecutado antes de detener
        activity = client.get(f"/api/v1/projects/{pid}/activity").json()
        assert len(activity[0]["tool_executions"]) == 1
        # No se publicó un mensaje de resultado falso
        msgs = client.get(f"/api/v1/projects/{pid}/conversations/{conv_id}/messages").json()
        assert not any(m["sender_type"] == "agent" for m in msgs)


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


async def test_inspect_worktree_diff_preserves_first_char_of_modified_file_and_sync_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.infrastructure.git import repo_manager

    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)
    (repo_dir / "frontend").mkdir(parents=True, exist_ok=True)
    (repo_dir / "frontend" / "next-env.d.ts").write_text("// initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add next-env"], cwd=repo_dir, check=True, capture_output=True
    )

    # Modifica solo en working tree -> `git status --short` emite ` M frontend/next-env.d.ts`
    (repo_dir / "frontend" / "next-env.d.ts").write_text("// modified\n", encoding="utf-8")
    info = await repo_manager.inspect_worktree_diff(
        worktree_path=repo_dir, branch_name="main", base_branch="main"
    )
    assert "frontend/next-env.d.ts" in info.files_changed
    assert "rontend/next-env.d.ts" not in info.files_changed

    # Verifica que sync_repo pase Authorization basic header sin exponer el token
    captured_args: list[list[str]] = []

    async def _fake_run_git(
        args: list[str],
        *,
        cwd: Path,
        timeout_seconds: float = 45.0,
        redact_token: str | None = None,
    ) -> repo_manager.GitCommandResult:
        captured_args.append(args)
        if "pull" in args:
            return repo_manager.GitCommandResult(
                returncode=0, stdout="Already up to date.", stderr=""
            )
        return repo_manager.GitCommandResult(returncode=0, stdout="main", stderr="")

    monkeypatch.setattr(repo_manager, "run_git", _fake_run_git)
    await repo_manager.sync_repo(repo_dir, token="ghp_super_secret_token")
    pull_cmd = captured_args[0]
    assert any(arg.startswith("http.extraHeader=AUTHORIZATION: basic ") for arg in pull_cmd)
    assert all("ghp_super_secret_token" not in arg for arg in pull_cmd)
