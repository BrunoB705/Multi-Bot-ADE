from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class ScriptedGateway:
    def __init__(self, handler) -> None:
        self._handler = handler

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        return self._handler(model_id, messages)


async def test_github_adapter_constraints_approval_and_mcp_bridge(tmp_path: Path) -> None:
    db_file = tmp_path / "phase4.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    seen_http_requests: list[dict[str, Any]] = []

    def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
        seen_http_requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("Authorization"),
            }
        )
        url_str = str(request.url)

        # GitHub GET issue
        if request.method == "GET" and url_str.endswith("/repos/bruno/repo-sandbox/issues/12"):
            return httpx.Response(
                200,
                json={
                    "number": 12,
                    "title": "Timeout en webhooks",
                    "state": "open",
                    "body": "Token accidental ghp_secret_test_token_999 en log",
                    "html_url": "https://github.com/bruno/repo-sandbox/issues/12",
                },
            )

        # GitHub POST create issue
        if request.method == "POST" and url_str.endswith("/repos/bruno/repo-sandbox/issues"):
            payload = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                201,
                json={
                    "number": 42,
                    "title": payload["title"],
                    "html_url": "https://github.com/bruno/repo-sandbox/issues/42",
                },
            )

        # MCP Streamable HTTP mock
        if request.method == "POST" and url_str == "https://mcp.local.test/rpc":
            rpc = json.loads(request.content.decode("utf-8"))
            if rpc["method"] == "tools/list":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc["id"],
                        "result": {
                            "tools": [
                                {"name": "search_docs", "description": "Busca en documentación"}
                            ]
                        },
                    },
                )
            if rpc["method"] == "tools/call":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc["id"],
                        "result": {
                            "content": [{"type": "text", "text": "Guía de circuit breakers v2"}]
                        },
                    },
                )

        return httpx.Response(404, json={"message": "Not Found"})

    transport = httpx.MockTransport(_mock_transport_handler)
    app.state.mcp_http_transport = transport

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        last = messages[-1]
        if last["role"] == "tool":
            return ModelResponse(content=f"Resultado verificado: {last['content']}")
        txt = str(last["content"]).lower()
        if "leer issue permitido" in txt:
            return ModelResponse(
                content="Consultando issue #12 en repo-sandbox.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_gh_ok",
                        name="github.get_issue",
                        arguments={"repo": "bruno/repo-sandbox", "issue_number": 12},
                    )
                ],
            )
        if "leer repo ajeno" in txt:
            return ModelResponse(
                content="Intentando leer repo fuera de allowed_repos.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_gh_deny",
                        name="github.get_issue",
                        arguments={"repo": "bruno/otro-repo-privado", "issue_number": 1},
                    )
                ],
            )
        if "crear issue" in txt:
            return ModelResponse(
                content="Solicito crear issue de remediación.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_gh_create",
                        name="github.create_issue",
                        arguments={
                            "repo": "bruno/repo-sandbox",
                            "title": "Fix: agregar circuit breaker",
                            "body": "Mitigación propuesta para incidente #12.",
                        },
                    )
                ],
            )
        if "borrar repo" in txt:
            return ModelResponse(
                content="Intentando borrar repo.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_gh_del",
                        name="github.delete_repo",
                        arguments={"repo": "bruno/repo-sandbox"},
                    )
                ],
            )
        if "buscar mcp" in txt:
            return ModelResponse(
                content="Consultando MCP docs.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_mcp_1",
                        name="mcp:docs.search_docs",
                        arguments={"query": "circuit breaker"},
                    )
                ],
            )
        return ModelResponse(content="Ok")

    vault = SecretVault(settings.master_key)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=vault,
        tool_gateway=ToolGateway(settings, secret_vault=vault, http_transport=transport),
        model_gateway_override=ScriptedGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Integraciones"}).json()["id"]

        # Verificar catálogo incluye herramientas GitHub
        catalog = client.get(f"/api/v1/projects/{pid}/tools/catalog").json()
        assert any(c["full_name"] == "github.create_issue" for c in catalog)

        # Guardar PAT cifrado
        secret_id = client.post(
            f"/api/v1/projects/{pid}/secrets",
            json={"name": "github_pat", "kind": "token", "value": "ghp_secret_test_token_999"},
        ).json()["id"]

        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "devops", "name": "DevOps"},
        ).json()["id"]

        # Permisos granulares acotados a bruno/repo-sandbox
        for action, policy in (
            ("get_issue", "allow_auto"),
            ("create_issue", "require_approval"),
        ):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={
                    "tool_name": "github",
                    "action_name": action,
                    "policy": policy,
                    "constraints_json": {
                        "allowed_repos": ["bruno/repo-sandbox"],
                        "credential_id": secret_id,
                    },
                },
            )

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "DevOps Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        # 1. Leer issue en repo permitido -> éxito + secreto inyectado y redactado en salida
        r1 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "leer issue permitido"},
        ).json()
        run1_id = r1["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        assert seen_http_requests[-1]["auth"] == "Bearer ghp_secret_test_token_999"
        execs1 = client.get(f"/api/v1/projects/{pid}/runs/{run1_id}/tool-executions").json()
        assert execs1[0]["status"] == "succeeded"
        assert "ghp_secret_test_token_999" not in json.dumps(execs1[0])
        assert "[REDACTED]" in execs1[0]["result_json"]["body"]

        # 2. Intentar leer repo fuera de allowed_repos -> bloqueado sin llamada HTTP
        req_count_before = len(seen_http_requests)
        r2 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "leer repo ajeno"},
        ).json()
        run2_id = r2["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        assert len(seen_http_requests) == req_count_before
        execs2 = client.get(f"/api/v1/projects/{pid}/runs/{run2_id}/tool-executions").json()
        assert execs2[0]["status"] == "permission_denied"

        # 3. Crear issue (riesgo alto) -> pausa en Approval -> aprobar -> crea issue #42
        r3 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "crear issue de fix"},
        ).json()
        run3_id = r3["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        appr = client.get(f"/api/v1/projects/{pid}/approvals?status=pending").json()[0]
        assert appr["tool_name"] == "github"
        assert appr["action_name"] == "create_issue"
        client.post(
            f"/api/v1/projects/{pid}/approvals/{appr['id']}/decide",
            json={"decision": "approved", "expected_args_sha256": appr["args_sha256"]},
        )
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        execs3 = client.get(f"/api/v1/projects/{pid}/runs/{run3_id}/tool-executions").json()
        assert execs3[0]["status"] == "succeeded"
        assert execs3[0]["result_json"]["number"] == 42

        # 4. github.delete_repo -> bloqueado incondicionalmente (CRITICAL)
        r4 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "borrar repo"},
        ).json()
        run4_id = r4["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        execs4 = client.get(f"/api/v1/projects/{pid}/runs/{run4_id}/tool-executions").json()
        assert execs4[0]["status"] == "permission_denied"

        # 5. Servidor MCP: registrar, descubrir tools, otorgar permiso y ejecutar
        mcp_srv = client.post(
            f"/api/v1/projects/{pid}/mcp-servers",
            json={
                "name": "docs",
                "transport": "streamable_http",
                "url": "https://mcp.local.test/rpc",
            },
        )
        assert mcp_srv.status_code == 201
        server_id = mcp_srv.json()["id"]

        discovered = client.get(f"/api/v1/projects/{pid}/mcp-servers/{server_id}/tools").json()
        assert discovered[0]["full_name"] == "mcp:docs.search_docs"

        client.put(
            f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
            json={
                "tool_name": "mcp:docs",
                "action_name": "search_docs",
                "policy": "allow_auto",
            },
        )
        r5 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "buscar mcp sobre circuit breaker"},
        ).json()
        run5_id = r5["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        execs5 = client.get(f"/api/v1/projects/{pid}/runs/{run5_id}/tool-executions").json()
        assert execs5[0]["status"] == "succeeded"
        assert "circuit breakers v2" in json.dumps(execs5[0]["result_json"])

        # 6. Persistencia global de Servidores MCP entre proyectos
        pid2 = client.post("/api/v1/projects", json={"name": "Segundo Proyecto"}).json()["id"]
        mcp_list_p2 = client.get(f"/api/v1/projects/{pid2}/mcp-servers").json()
        assert any(s["id"] == server_id and s["name"] == "docs" for s in mcp_list_p2)
        discovered_p2 = client.get(
            f"/api/v1/projects/{pid2}/mcp-servers/{server_id}/tools"
        ).json()
        assert discovered_p2[0]["full_name"] == "mcp:docs.search_docs"
