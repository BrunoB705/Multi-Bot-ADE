from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RunStatus
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway, ToolSpec
from app.tools.github_adapter import ToolExecutionContext
from tests.helpers import TEST_MASTER_KEY


class _InspectableFastModeGateway:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        del messages, timeout_seconds, extra_headers
        tool_names = [str(t["function"]["name"]) for t in (tools or [])]
        self.calls.append(tool_names)
        step = len(self.calls)
        if step == 1:
            # Ejecuta tool MEDIUM con policy require_approval -> en fast_mode debe correr directo
            return ModelResponse(
                content="",
                tool_calls=[
                    ModelToolCall(
                        id="tc_write_1",
                        name="sandbox.write_file",
                        arguments={"relative_path": "fast_out.txt", "content": "hola fast"},
                    )
                ],
                model_id=model_id,
            )
        if step == 2:
            # Intenta comando destructivo CRITICAL -> debe seguir bloqueado
            return ModelResponse(
                content="",
                tool_calls=[
                    ModelToolCall(
                        id="tc_crit_1",
                        name="sandbox.run_command",
                        arguments={"command": "rm -rf /"},
                    )
                ],
                model_id=model_id,
            )
        if step == 3:
            # Intenta tool explícitamente DENY -> debe respetar el DENY
            return ModelResponse(
                content="",
                tool_calls=[
                    ModelToolCall(
                        id="tc_deny_1",
                        name="git.log",
                        arguments={},
                    )
                ],
                model_id=model_id,
            )
        return ModelResponse(content="Rutina en modo directo finalizada.", model_id=model_id)


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "fast_mode.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
        enable_lazy_tool_catalog=True,
    )
    return create_app(settings_override=settings)


@pytest.mark.asyncio
async def test_fast_mode_routines_crud_runtime_and_live_activity(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "FastMode Project"}).json()["id"]
        agent = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "runner", "name": "Runner"},
        ).json()

        # Permisos: >6 tools para que el catálogo lazy normalmente se active,
        # incluyendo require_approval en write_file y DENY explícito en git.log.
        for tool_name, action_name, policy in (
            ("sandbox", "read_file", "allow_auto"),
            ("sandbox", "list_files", "allow_auto"),
            ("sandbox", "search_text", "allow_auto"),
            ("sandbox", "write_file", "require_approval"),
            ("sandbox", "run_command", "require_approval"),
            ("git", "status", "allow_auto"),
            ("git", "diff", "allow_auto"),
            ("git", "log", "deny"),
        ):
            res = client.put(
                f"/api/v1/projects/{pid}/agents/{agent['id']}/permissions",
                json={"tool_name": tool_name, "action_name": action_name, "policy": policy},
            )
            assert res.status_code == 200

        # 1. Global routine con fast_mode=True -> activar en proyecto hereda fast_mode=True
        gr_res = client.post(
            "/api/v1/routines/global",
            json={
                "name": "Global Directa",
                "instruction": "Ejecutar chequeo directo.",
                "interval_minutes": 30,
                "fast_mode": True,
            },
        )
        assert gr_res.status_code == 201
        assert gr_res.json()["fast_mode"] is True

        act_res = client.post(
            f"/api/v1/projects/{pid}/routines/from-global/{gr_res.json()['id']}",
            json={"agent_id": agent["id"], "start_immediately": False},
        )
        assert act_res.status_code == 201
        routine = act_res.json()
        assert routine["fast_mode"] is True

        # Disparar rutina manualmente (genera AgentRun con fast_mode=True en input_json)
        trig = client.post(f"/api/v1/projects/{pid}/routines/{routine['id']}/trigger")
        assert trig.status_code == 200
        run_id = trig.json()["run_id"]
        assert run_id

        # 2. Ejecutar runtime y observar: sin catálogo lazy, sin bloqueo en MEDIUM,
        # con bloqueo en CRITICAL y DENY, y sin escribir checkpoint_json en pasos intermedios.
        llm = _InspectableFastModeGateway()
        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(app.state.settings.master_key),
            model_gateway_override=llm,
        )

        # Espiar escrituras persistidas a `checkpoint_json` durante el run en fast_mode
        checkpoint_writes: list[Any] = []
        original_execute = runtime._tool_gateway.execute

        async def _spied_execute(session, **kwargs):
            from app.infrastructure.db.models import AgentRun

            async with app.state.session_factory() as ro_session:
                row = await ro_session.get(AgentRun, run_id)
                checkpoint_writes.append(row.checkpoint_json if row else None)
            return await original_execute(session, **kwargs)

        runtime._tool_gateway.execute = _spied_execute  # type: ignore[method-assign]

        async with app.state.session_factory() as run_session:
            done = await runtime.execute_run(run_session, run_id)

        assert done.status == RunStatus.COMPLETED.value
        assert done.result_text == "Rutina en modo directo finalizada."

        # 3a) Sin catálogo lazy: las tools permitidas van directo, sin tools.search/describe
        first_tools = llm.calls[0]
        assert "sandbox.write_file" in first_tools
        assert "sandbox.list_files" in first_tools
        assert "tools.search" not in first_tools
        assert "tools.describe" not in first_tools

        # 3b) checkpoint_json no crece en pasos intermedios (inicio + fin)
        assert len(checkpoint_writes) == 3
        initial_msgs_len = len((checkpoint_writes[0] or {}).get("messages", []))
        assert all(
            len((cp or {}).get("messages", [])) == initial_msgs_len for cp in checkpoint_writes
        )
        assert len((done.checkpoint_json or {}).get("messages", [])) > initial_msgs_len

        # 3c) sandbox.write_file (MEDIUM con require_approval) se auto-ejecutó sin pausar;
        # `rm -rf /` (CRITICAL) y `git.log` (DENY) fueron denegados.
        assert (app.state.settings.sandbox_root / "fast_out.txt").read_text(
            encoding="utf-8"
        ) == "hola fast"
        execs = client.get(f"/api/v1/projects/{pid}/runs/{run_id}/tool-executions").json()
        by_action = {f"{e['tool_name']}.{e['action_name']}": e for e in execs}
        assert by_action["sandbox.write_file"]["status"] == "succeeded"
        assert by_action["sandbox.run_command"]["status"] == "permission_denied"
        assert by_action["git.log"]["status"] == "permission_denied"

        # 4. Activity expone fast_mode y args_preview
        activity = client.get(f"/api/v1/projects/{pid}/activity").json()
        run_summary = next(item for item in activity if item["id"] == run_id)
        assert run_summary["fast_mode"] is True
        write_te = next(
            t for t in run_summary["tool_executions"] if t["tool"] == "sandbox.write_file"
        )
        assert write_te["args_preview"] == "fast_out.txt"


@pytest.mark.asyncio
async def test_activity_shows_tool_execution_while_running(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    tool_entered = asyncio.Event()
    allow_finish = asyncio.Event()

    async def _slow_handler(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
        del args, ctx
        tool_entered.set()
        await allow_finish.wait()
        return {"ok": True}

    gateway = ToolGateway(
        app.state.settings, secret_vault=SecretVault(app.state.settings.master_key)
    )
    from app.domain.enums import RiskLevel

    gateway._registry["sandbox.slow_check"] = ToolSpec(
        tool_name="sandbox",
        action_name="slow_check",
        description="Tool lenta de prueba",
        risk_level=RiskLevel.LOW,
        parameters_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        handler=_slow_handler,
    )

    class _SlowToolLLM:
        def __init__(self) -> None:
            self.n = 0

        async def complete(
            self, *, model_id: str, messages: list[dict[str, Any]], **kwargs: Any
        ) -> ModelResponse:
            del messages, kwargs
            self.n += 1
            if self.n == 1:
                return ModelResponse(
                    content="",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_slow_1",
                            name="sandbox.slow_check",
                            arguments={"query": "estado-en-vivo"},
                        )
                    ],
                    model_id=model_id,
                )
            return ModelResponse(content="Listo", model_id=model_id)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as ac:
        from app.api.deps import bootstrap_owner_user
        from app.infrastructure.db.session import init_db_schema

        await init_db_schema(app.state.engine)
        async with app.state.session_factory() as s:
            await bootstrap_owner_user(s, app.state.settings)

        await ac.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = (await ac.post("/api/v1/projects", json={"name": "LiveActivity"})).json()["id"]
        agent = (
            await ac.post(
                f"/api/v1/projects/{pid}/agents",
                json={"slug": "livebot", "name": "LiveBot"},
            )
        ).json()
        await ac.put(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/permissions",
            json={"tool_name": "sandbox", "action_name": "slow_check", "policy": "allow_auto"},
        )
        routine = (
            await ac.post(
                f"/api/v1/projects/{pid}/routines",
                json={
                    "agent_id": agent["id"],
                    "name": "Live Routine",
                    "instruction": "Probar live activity.",
                    "fast_mode": True,
                },
            )
        ).json()
        run_id = (
            await ac.post(f"/api/v1/projects/{pid}/routines/{routine['id']}/trigger")
        ).json()["run_id"]

        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(app.state.settings.master_key),
            tool_gateway=gateway,
            model_gateway_override=_SlowToolLLM(),
        )

        async def _run_bg() -> None:
            async with app.state.session_factory() as rs:
                await runtime.execute_run(rs, run_id)

        task = asyncio.create_task(_run_bg())
        await asyncio.wait_for(tool_entered.wait(), timeout=5.0)

        live_act = (await ac.get(f"/api/v1/projects/{pid}/activity")).json()
        running_item = next(item for item in live_act if item["id"] == run_id)
        assert running_item["status"] == "running"
        assert running_item["fast_mode"] is True
        assert len(running_item["tool_executions"]) == 1
        assert running_item["tool_executions"][0]["tool"] == "sandbox.slow_check"
        assert running_item["tool_executions"][0]["status"] == "running"
        assert running_item["tool_executions"][0]["args_preview"] == "estado-en-vivo"

        allow_finish.set()
        await task

        final_act = (await ac.get(f"/api/v1/projects/{pid}/activity")).json()
        done_item = next(item for item in final_act if item["id"] == run_id)
        assert done_item["status"] == "completed"
        assert done_item["tool_executions"][0]["status"] == "succeeded"
        assert done_item["tool_executions"][0]["duration_ms"] is not None
