from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RiskLevel
from app.infrastructure.llm.gateway import (
    ModelGatewayError,
    ModelResponse,
    ModelToolCall,
)
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway, ToolSpec, build_default_tool_registry
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class FailingOrScriptedGateway:
    def __init__(self, fn) -> None:
        self._fn = fn

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        return self._fn(model_id, messages)


async def test_failure_modes_llm_down_tool_timeout_and_rejected_approval(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    db_file = tmp_path / "failures.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox,
        default_tool_timeout_seconds=0.05,
    )
    app = create_app(settings_override=settings)

    async def _slow_tool(args: dict[str, Any], ctx) -> dict[str, Any]:
        await asyncio.sleep(0.5)
        return {"ok": True}

    registry = build_default_tool_registry()
    registry["sandbox.slow_op"] = ToolSpec(
        tool_name="sandbox",
        action_name="slow_op",
        description="Herramienta lenta para probar timeout.",
        risk_level=RiskLevel.LOW,
        parameters_schema={"type": "object", "properties": {}},
        handler=_slow_tool,
    )

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        last = messages[-1]
        if last["role"] == "tool":
            return ModelResponse(content=f"Recibí error/resultado: {last['content']}")
        txt = str(last["content"]).lower()
        if "llm caido" in txt:
            raise ModelGatewayError("Upstream 503 Service Unavailable")
        if "timeout tool" in txt:
            return ModelResponse(
                content="Ejecutando herramienta lenta.",
                tool_calls=[
                    ModelToolCall(id="tc_slow", name="sandbox.slow_op", arguments={})
                ],
            )
        if "rechazar aprobacion" in txt:
            return ModelResponse(
                content="Pido escribir reporte.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_rej",
                        name="sandbox.write_draft_report",
                        arguments={"filename": "no_escribir.md", "content": "borrador"},
                    )
                ],
            )
        return ModelResponse(content="Ok")

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        tool_gateway=ToolGateway(settings, registry=registry),
        model_gateway_override=FailingOrScriptedGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Fallos"}).json()["id"]
        aid = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "resiliente", "name": "Resiliente"},
        ).json()["id"]

        client.put(
            f"/api/v1/projects/{pid}/agents/{aid}/permissions",
            json={"tool_name": "sandbox", "action_name": "slow_op", "policy": "allow_auto"},
        )
        client.put(
            f"/api/v1/projects/{pid}/agents/{aid}/permissions",
            json={
                "tool_name": "sandbox",
                "action_name": "write_draft_report",
                "policy": "require_approval",
            },
        )

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Fallos", "agent_ids": [aid]},
        ).json()["id"]

        # 1. Proveedor LLM no disponible -> run failed + agent observable_status failed
        r1 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Probar llm caido"},
        ).json()
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        runs = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert runs[r1["enqueued_run_ids"][0]]["status"] == "failed"
        agent_info = client.get(f"/api/v1/projects/{pid}/agents/{aid}").json()
        assert agent_info["observable_status"] == "failed"

        # 2. Timeout de herramienta -> ToolExecution failed, corrida sigue y cierra cleanly
        r2 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Probar timeout tool"},
        ).json()
        run2_id = r2["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        execs2 = client.get(
            f"/api/v1/projects/{pid}/runs/{run2_id}/tool-executions"
        ).json()
        assert execs2[0]["status"] == "failed"

        # 3. Aprobación rechazada -> archivo NO se escribe y doble decisión da 409
        r3 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Probar rechazar aprobacion"},
        ).json()
        run3_id = r3["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        appr = client.get(f"/api/v1/projects/{pid}/approvals?status=pending").json()[0]
        dec1 = client.post(
            f"/api/v1/projects/{pid}/approvals/{appr['id']}/decide",
            json={"decision": "rejected", "decision_note": "No autorizado"},
        )
        assert dec1.status_code == 200
        dec2 = client.post(
            f"/api/v1/projects/{pid}/approvals/{appr['id']}/decide",
            json={"decision": "approved"},
        )
        assert dec2.status_code == 409

        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        assert not (sandbox / "drafts" / "no_escribir.md").exists()
        execs3 = client.get(
            f"/api/v1/projects/{pid}/runs/{run3_id}/tool-executions"
        ).json()
        assert execs3[0]["status"] == "rejected"
