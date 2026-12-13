from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import (
    ModelGatewayError,
    ModelResponse,
    ModelToolCall,
)
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.runtime.scheduler import tick_due_routines
from app.tools.gateway import ToolGateway
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class DualModelSpyGateway:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.models_called: list[str] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.models_called.append(model_id)
        return self._handler(model_id, messages)


async def test_phase6_talker_reasoner_budget_routines_and_ops_tools(tmp_path: Path) -> None:
    db_file = tmp_path / "phase6.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    def _http_mock(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://status.example.test/health":
            return httpx.Response(200, text="OK healthy")
        if "cloudflare.com" in str(request.url):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404)

    transport = httpx.MockTransport(_http_mock)
    fail_next = {"value": False}

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        if fail_next["value"]:
            raise ModelGatewayError("Fallo simulado de rutina")
        last = messages[-1]
        if last["role"] == "tool":
            return ModelResponse(
                content=f"Verificado: {last['content']}",
                input_tokens=60,
                output_tokens=60,
                model_id=model_id,
            )
        txt = str(last["content"]).lower()
        if "chequear estado" in txt:
            return ModelResponse(
                content="Consultando endpoint permitido.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_probe_1",
                        name="http.probe",
                        arguments={"url": "https://status.example.test/health"},
                    )
                ],
                input_tokens=40,
                output_tokens=30,
                model_id=model_id,
            )
        if "purgar cache" in txt:
            return ModelResponse(
                content="Solicito purgar caché Cloudflare.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_cf_1",
                        name="cloudflare.purge_cache",
                        arguments={"zone_id": "zone_123"},
                    )
                ],
                input_tokens=30,
                output_tokens=20,
                model_id=model_id,
            )
        return ModelResponse(
            content=f"Respondido por {model_id}",
            input_tokens=80,
            output_tokens=50,
            model_id=model_id,
        )

    spy = DualModelSpyGateway(_script)
    vault = SecretVault(settings.master_key)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=vault,
        tool_gateway=ToolGateway(settings, secret_vault=vault, http_transport=transport),
        model_gateway_override=spy,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Automatización"}).json()["id"]

        # 1. Agente con Talker rápido + Reasoner profundo + presupuesto diario de 120 tokens
        talker_agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "monitor",
                "name": "Monitor",
                "model_id": "reasoner-pro",
                "talker_model_id": "talker-fast",
                "daily_token_budget": 120,
            },
        ).json()["id"]

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Monitor Chat", "agent_ids": [talker_agent_id]},
        ).json()["id"]

        # Sin herramientas expuestas -> usa talker-fast (consume 130 tokens > presupuesto 120)
        r1 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Hola monitor"},
        ).json()
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        assert spy.models_called[-1] == "talker-fast"

        # Segunda corrida supera daily_token_budget (130 >= 120) -> falla explícitamente
        r2 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Otra consulta"},
        ).json()
        run2_id = r2["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        runs_map = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert runs_map[run2_id]["status"] == "failed"
        assert "Presupuesto diario" in (runs_map[run2_id]["error_message"] or "")

        # 2. Subir presupuesto y dar permisos de http.probe + cloudflare.purge_cache -> usa Reasoner
        client.patch(
            f"/api/v1/projects/{pid}/agents/{talker_agent_id}",
            json={"daily_token_budget": 10000},
        )
        client.put(
            f"/api/v1/projects/{pid}/agents/{talker_agent_id}/permissions",
            json={
                "tool_name": "http",
                "action_name": "probe",
                "policy": "allow_auto",
                "constraints_json": {"allowed_domains": ["status.example.test"]},
            },
        )
        client.put(
            f"/api/v1/projects/{pid}/agents/{talker_agent_id}/permissions",
            json={
                "tool_name": "cloudflare",
                "action_name": "purge_cache",
                "policy": "require_approval",
                "constraints_json": {"allowed_zones": ["zone_123"]},
            },
        )

        # Rutina programada inmediata que ejecuta http.probe
        routine = client.post(
            f"/api/v1/projects/{pid}/routines",
            json={
                "agent_id": talker_agent_id,
                "name": "Healthcheck",
                "instruction": "Chequear estado de status.example.test",
                "interval_minutes": 15,
                "max_consecutive_failures": 2,
                "start_immediately": True,
            },
        ).json()

        async with app.state.session_factory() as s:
            fired = await tick_due_routines(s)
        assert fired == 1

        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        # Al tener herramientas activas, usó reasoner-pro
        assert spy.models_called[-1] == "reasoner-pro"
        execs_r = client.get(
            f"/api/v1/projects/{pid}/routines/{routine['id']}/executions"
        ).json()
        assert execs_r[0]["status"] == "completed"

        # 3. Auto-pausa de rutina tras max_consecutive_failures = 2
        fail_next["value"] = True
        for _ in range(2):
            client.post(f"/api/v1/projects/{pid}/routines/{routine['id']}/trigger")
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
            )
        routines_after = client.get(f"/api/v1/projects/{pid}/routines").json()
        assert routines_after[0]["is_enabled"] is False
        assert routines_after[0]["consecutive_failures"] == 2
        assert routines_after[0]["execution_count"] == 3

        # Eliminar rutina existente
        del_r = client.delete(f"/api/v1/projects/{pid}/routines/{routine['id']}")
        assert del_r.status_code == 204
        assert client.get(f"/api/v1/projects/{pid}/routines").json() == []

        # 4. Cloudflare purge_cache exige aprobación humana
        fail_next["value"] = False
        r_cf = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Por favor purgar cache"},
        ).json()
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        apprs = client.get(f"/api/v1/projects/{pid}/approvals?status=pending").json()
        assert any(
            a["tool_name"] == "cloudflare" and a["action_name"] == "purge_cache"
            for a in apprs
        )
        assert r_cf["enqueued_run_ids"][0] == apprs[0]["run_id"]
        assert r1["enqueued_run_ids"][0] != r2["enqueued_run_ids"][0]
