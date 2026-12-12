from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import ModelResponse
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class _EchoWebhookGateway:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        del tools, timeout_seconds, extra_headers
        user_msgs = [str(m.get("content", "")) for m in messages if m.get("role") == "user"]
        last = user_msgs[-1] if user_msgs else ""
        self.prompts.append(last)
        return ModelResponse(content=f"Procesado webhook: {last[-400:]}", model_id=model_id)


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "wf_webhooks.db"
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
async def test_workflow_inbound_webhook_trigger_and_auth(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Webhooks Proj"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "hooker", "name": "Hooker"},
        ).json()

        wf = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={
                "name": "Ingesta Webhook",
                "graph_json": {
                    "nodes": [
                        {
                            "id": "trigger-1",
                            "type": "trigger",
                            "position": {"x": 0, "y": 0},
                            "data": {"label": "Webhook", "triggerKind": "webhook"},
                        },
                        {
                            "id": "agent-1",
                            "type": "agent",
                            "position": {"x": 300, "y": 0},
                            "data": {
                                "label": "Analizar",
                                "agentId": ag["id"],
                                "prompt": "Procesá evento: {{input}}",
                                "fastMode": True,
                            },
                        },
                    ],
                    "edges": [{"id": "e1", "source": "trigger-1", "target": "agent-1"}],
                },
            },
        ).json()

        # Sin habilitar debe responder 404
        assert (
            client.post(
                f"/api/v1/webhooks/workflows/{wf['id']}",
                json={"event": "push"},
            ).status_code
            == 404
        )

        # Generar token
        tok_res = client.post(f"/api/v1/projects/{pid}/workflows/{wf['id']}/webhook-token")
        assert tok_res.status_code == 200
        token = tok_res.json()["token"]
        assert len(token) >= 24

        # Token ausente o inválido -> 401
        assert (
            client.post(f"/api/v1/webhooks/workflows/{wf['id']}", json={"a": 1}).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/v1/webhooks/workflows/{wf['id']}",
                headers={"Authorization": "Bearer wrong-token"},
                json={"a": 1},
            ).status_code
            == 401
        )

        # Disparo válido -> 202 Accepted
        trig_res = client.post(
            f"/api/v1/webhooks/workflows/{wf['id']}",
            headers={"Authorization": f"Bearer {token}"},
            json={"evento": "deploy_ok", "servicio": "api"},
        )
        assert trig_res.status_code == 202
        wf_run_id = trig_res.json()["workflow_run_id"]

        gw = _EchoWebhookGateway()
        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(TEST_MASTER_KEY),
            model_gateway_override=gw,
        )
        for _ in range(5):
            if not await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="wf-webhook-worker",
            ):
                break

        detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{wf_run_id}"
        ).json()
        assert detail["status"] == "completed"
        assert detail["trigger_mode"] == "webhook"
        by_node = {nr["node_id"]: nr for nr in detail["node_runs"]}
        assert "deploy_ok" in (by_node["trigger-1"]["output_text"] or "")
        assert "deploy_ok" in (by_node["agent-1"]["output_text"] or "")

        # Deshabilitar webhook -> vuelve a 404
        del_res = client.delete(f"/api/v1/projects/{pid}/workflows/{wf['id']}/webhook-token")
        assert del_res.status_code == 200
        assert del_res.json()["webhook_enabled"] is False
        assert (
            client.post(
                f"/api/v1/webhooks/workflows/{wf['id']}",
                headers={"Authorization": f"Bearer {token}"},
                json={"evento": "post_disable"},
            ).status_code
            == 404
        )


@pytest.mark.asyncio
async def test_workflow_outbound_webhook_ssrf_and_delivery(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    sent_payloads: list[dict[str, Any]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(
            {
                "url": str(request.url),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"ok": True})

    mock_transport = httpx.MockTransport(_mock_handler)
    tool_gw = ToolGateway(
        app.state.settings,
        secret_vault=SecretVault(TEST_MASTER_KEY),
        http_transport=mock_transport,
    )
    runtime = AgentRuntime(
        settings=app.state.settings,
        secret_vault=SecretVault(TEST_MASTER_KEY),
        tool_gateway=tool_gw,
        model_gateway_override=_EchoWebhookGateway(),
    )

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Outbound Hook"}).json()["id"]

        # 1. Bloqueo SSRF contra 127.0.0.1
        wf_ssrf = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={
                "name": "SSRF Test",
                "graph_json": {
                    "nodes": [
                        {
                            "id": "t1",
                            "type": "trigger",
                            "position": {"x": 0, "y": 0},
                            "data": {"triggerKind": "input", "inputText": "hola"},
                        },
                        {
                            "id": "out-hook",
                            "type": "output",
                            "position": {"x": 300, "y": 0},
                            "data": {
                                "outputKind": "webhook",
                                "title": "Local",
                                "webhookUrl": "http://127.0.0.1:8080/internal",
                            },
                        },
                    ],
                    "edges": [{"id": "e1", "source": "t1", "target": "out-hook"}],
                },
            },
        ).json()
        r_ssrf = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_ssrf['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        for _ in range(5):
            if not await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="wf-ssrf-worker",
            ):
                break
        ssrf_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_ssrf['id']}/runs/{r_ssrf['id']}"
        ).json()
        assert ssrf_detail["status"] == "failed"
        assert "bloqueado" in (ssrf_detail["error_message"] or "").lower()
        assert sent_payloads == []

        # 2. Entrega exitosa a URL pública vía MockTransport
        wf_ok = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={
                "name": "Hook OK",
                "graph_json": {
                    "nodes": [
                        {
                            "id": "t1",
                            "type": "trigger",
                            "position": {"x": 0, "y": 0},
                            "data": {"triggerKind": "input", "inputText": "Resumen listo"},
                        },
                        {
                            "id": "out-hook",
                            "type": "output",
                            "position": {"x": 300, "y": 0},
                            "data": {
                                "outputKind": "webhook",
                                "title": "Notificar Slack Proxy",
                                "webhookUrl": "https://hooks.example.com/ade",
                            },
                        },
                    ],
                    "edges": [{"id": "e1", "source": "t1", "target": "out-hook"}],
                },
            },
        ).json()
        r_ok = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        for _ in range(5):
            if not await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="wf-ok-worker",
            ):
                break
        ok_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_ok['id']}/runs/{r_ok['id']}"
        ).json()
        assert ok_detail["status"] == "completed"
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["url"] == "https://hooks.example.com/ade"
        assert sent_payloads[0]["body"]["body"] == "Resumen listo"
