from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.db.models import ToolPermission
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class RecordingScriptedGateway:
    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self.recorded_messages: list[list[dict[str, Any]]] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.recorded_messages.append(list(messages))
        return self._responses.pop(0)


async def test_multi_tool_call_pause_and_resume_completes_remaining_tools(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "multi_tool.db"
    sandbox_dir = tmp_path / "sandbox"
    sandbox_dir.mkdir()
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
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
        project_id = client.post("/api/v1/projects", json={"name": "MultiTool"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "operador", "name": "Operador"},
        ).json()["id"]

        for tool_name, action_name, policy in [
            ("sandbox", "write_draft_report", "require_approval"),
            ("board", "post_note", "allow_auto"),
        ]:
            assert (
                client.put(
                    f"/api/v1/projects/{project_id}/agents/{agent_id}/permissions",
                    json={
                        "tool_name": tool_name,
                        "action_name": action_name,
                        "policy": policy,
                        "constraints_json": {},
                    },
                ).status_code
                == 200
            )

        conv_id = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "MultiTool Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        post_res = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Creá el borrador y dejá nota en el board"},
        )
        assert post_res.status_code == 201
        run_id = post_res.json()["enqueued_run_ids"][0]

        scripted = RecordingScriptedGateway(
            [
                ModelResponse(
                    content="Ejecutando borrador y nota...",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_1",
                            name="sandbox.write_draft_report",
                            arguments={"filename": "plan.md", "content": "# Plan\nOK"},
                        ),
                        ModelToolCall(
                            id="tc_2",
                            name="board.post_note",
                            arguments={
                                "kind": "progress",
                                "title": "Borrador listo",
                                "content": "Se creó plan.md",
                            },
                        ),
                    ],
                ),
                ModelResponse(content="Listo: ambos pasos completados."),
            ]
        )
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(TEST_MASTER_KEY),
            model_gateway_override=scripted,
        )

        # Paso 1: tc_1 pausa por aprobación y guarda tc_2 en remaining_tool_calls
        assert (
            await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="w1",
            )
            is True
        )
        run_state = client.get(f"/api/v1/projects/{project_id}/runs").json()[0]
        assert run_state["id"] == run_id
        assert run_state["status"] == "awaiting_approval"

        # Aprobar tc_1
        approvals = client.get(
            f"/api/v1/projects/{project_id}/approvals", params={"status": "pending"}
        ).json()
        assert len(approvals) == 1
        appr = approvals[0]
        assert (
            client.post(
                f"/api/v1/projects/{project_id}/approvals/{appr['id']}/decide",
                json={"decision": "approved", "expected_args_sha256": appr["args_sha256"]},
            ).status_code
            == 200
        )

        # Paso 2: reanuda tc_1, ejecuta tc_2 remanente y recién luego invoca al LLM
        assert (
            await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="w1",
            )
            is True
        )
        run_after = client.get(f"/api/v1/projects/{project_id}/runs").json()[0]
        assert run_after["status"] == "completed"

        # Verificar que el segundo llamado al LLM recibió respuestas para tc_1 y tc_2
        assert len(scripted.recorded_messages) == 2
        second_call_tool_ids = [
            m["tool_call_id"] for m in scripted.recorded_messages[1] if m.get("role") == "tool"
        ]
        assert second_call_tool_ids == ["tc_1", "tc_2"]

        # Verificar efectos reales de ambas tools
        assert (sandbox_dir / "drafts" / "plan.md").exists()
        notes = client.get(f"/api/v1/projects/{project_id}/board/notes").json()
        assert len(notes) == 1
        assert notes[0]["title"] == "Borrador listo"


async def test_crud_deletes_and_mcp_input_schema_exposure(tmp_path: Path) -> None:
    db_file = tmp_path / "crud_mcp.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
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
        project_id = client.post("/api/v1/projects", json={"name": "CrudProj"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "bot1", "name": "Bot 1"},
        ).json()["id"]

        # Memory PUT + DELETE
        assert (
            client.put(
                f"/api/v1/projects/{project_id}/agents/{agent_id}/memory/style",
                json={"content": "Responder breve"},
            ).status_code
            == 200
        )
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/agents/{agent_id}/memory/style"
            ).status_code
            == 204
        )
        assert client.get(f"/api/v1/projects/{project_id}/agents/{agent_id}/memory").json() == []

        # Secret + Provider DELETE
        secret_id = client.post(
            f"/api/v1/projects/{project_id}/secrets",
            json={"name": "tok1", "kind": "token", "value": "super-secret"},
        ).json()["id"]
        prov_id = client.post(
            f"/api/v1/projects/{project_id}/providers",
            json={
                "name": "Local",
                "provider_type": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
                "credential_id": secret_id,
            },
        ).json()["id"]
        assert (
            client.delete(f"/api/v1/projects/{project_id}/providers/{prov_id}").status_code == 204
        )
        assert (
            client.delete(f"/api/v1/projects/{project_id}/secrets/{secret_id}").status_code == 204
        )

        # Permission DELETE
        perm_id = client.put(
            f"/api/v1/projects/{project_id}/agents/{agent_id}/permissions",
            json={
                "tool_name": "board",
                "action_name": "list_notes",
                "policy": "allow_auto",
                "constraints_json": {},
            },
        ).json()["id"]
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/agents/{agent_id}/permissions/{perm_id}"
            ).status_code
            == 204
        )

        # MCP discovery incluye input_schema y ToolGateway lo expone al LLM
        def _mcp_mock(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "tools": [
                            {
                                "name": "search_docs",
                                "description": "Busca docs",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"query": {"type": "string"}},
                                    "required": ["query"],
                                },
                            }
                        ]
                    },
                },
            )

        client.app.state.mcp_http_transport = httpx.MockTransport(_mcp_mock)  # type: ignore[attr-defined]
        mcp_id = client.post(
            f"/api/v1/projects/{project_id}/mcp-servers",
            json={"name": "docs", "url": "https://mcp.example.test/rpc"},
        ).json()["id"]
        discovered = client.get(
            f"/api/v1/projects/{project_id}/mcp-servers/{mcp_id}/tools"
        ).json()
        assert len(discovered) == 1
        assert discovered[0]["input_schema"]["required"] == ["query"]

        gw = ToolGateway(settings)
        perm_obj = ToolPermission(
            project_id=project_id,
            agent_id=agent_id,
            tool_name="mcp:docs",
            action_name="search_docs",
            policy="allow_auto",
            constraints_json={
                "input_schema": discovered[0]["input_schema"],
                "description": discovered[0]["description"],
            },
        )
        exposed = gw.list_tools_for_permissions([perm_obj])
        assert len(exposed) == 1
        assert exposed[0]["function"]["parameters"]["required"] == ["query"]
        assert exposed[0]["function"]["description"] == "Busca docs"
