from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class HeaderSpyGateway:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.headers_seen: list[dict[str, str] | None] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.headers_seen.append(extra_headers)
        return self._handler(model_id, messages)


async def test_opencode_session_header_human_input_board_and_metrics(tmp_path: Path) -> None:
    db_file = tmp_path / "phase3.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        last = messages[-1]
        if last["role"] == "tool":
            content = str(last["content"])
            if "human_response" in content:
                return ModelResponse(
                    content=f"Continuando con tu respuesta: {content}",
                    input_tokens=30,
                    output_tokens=20,
                    model_id=model_id,
                )
            if "note_id" in content:
                return ModelResponse(
                    content="Nota publicada en el tablero.",
                    input_tokens=25,
                    output_tokens=15,
                    model_id=model_id,
                )
            return ModelResponse(
                content=f"Notas leídas: {content}",
                input_tokens=25,
                output_tokens=15,
                model_id=model_id,
            )

        text = str(last["content"]).lower()
        if "pedir dato" in text:
            return ModelResponse(
                content="Necesito confirmar el entorno destino antes de seguir.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_hi_1",
                        name="task.request_human_input",
                        arguments={
                            "title": "Confirmar entorno",
                            "question": "¿Aplicamos en staging o sandbox?",
                            "priority": "high",
                        },
                    )
                ],
                input_tokens=40,
                output_tokens=25,
                model_id=model_id,
            )
        if "publicar nota" in text:
            return ModelResponse(
                content="Registro el hallazgo en el tablero.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_bn_1",
                        name="board.post_note",
                        arguments={
                            "kind": "finding",
                            "title": "Pool HTTP saturado",
                            "content": "El worker de pagos alcanza el límite de sockets.",
                        },
                    )
                ],
                input_tokens=35,
                output_tokens=20,
                model_id=model_id,
            )
        if "leer notas" in text:
            return ModelResponse(
                content="Consultando el tablero.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_bn_2",
                        name="board.list_notes",
                        arguments={"limit": 5},
                    )
                ],
                input_tokens=20,
                output_tokens=15,
                model_id=model_id,
            )
        return ModelResponse(content="Listo", input_tokens=10, output_tokens=10, model_id=model_id)

    spy = HeaderSpyGateway(_script)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=spy,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Workspace Fase 3"}).json()["id"]

        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "analista",
                "name": "Analista",
                "config_json": {"send_opencode_session": True},
            },
        ).json()["id"]

        for tool_name, action_name in (
            ("task", "request_human_input"),
            ("board", "post_note"),
            ("board", "list_notes"),
        ):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={"tool_name": tool_name, "action_name": action_name, "policy": "allow_auto"},
            )

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Analista", "agent_ids": [agent_id]},
        ).json()["id"]

        # 1. Human input request -> pausa awaiting_input -> respuesta humana reanuda
        r_hi = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Por favor pedir dato al usuario"},
        ).json()
        run_hi_id = r_hi["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        # Verificar que x-opencode-session y x-agentscope-* fueron enviados
        assert spy.headers_seen[0] == {
            "x-opencode-session": f"ade-{conv_id}",
            "x-agentscope-session": conv_id,
            "x-agentscope-title": "Chat Analista",
            "x-agentscope-project": "Workspace Fase 3",
        }

        agent_state = client.get(f"/api/v1/projects/{pid}/agents/{agent_id}").json()
        assert agent_state["observable_status"] == "waiting_for_input"

        pending_tasks = client.get(
            f"/api/v1/projects/{pid}/tasks?requires_human=true&status=awaiting_input"
        ).json()
        assert len(pending_tasks) == 1
        task_id = pending_tasks[0]["id"]
        assert pending_tasks[0]["run_id"] == run_hi_id

        # Responder desde bandeja humana -> reanuda el AgentRun
        resp = client.post(
            f"/api/v1/projects/{pid}/tasks/{task_id}/respond",
            json={"response_text": "Usar entorno staging"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "done"

        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        runs_map = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert runs_map[run_hi_id]["status"] == "completed"
        assert "Usar entorno staging" in (runs_map[run_hi_id]["result_text"] or "")

        # 2. Board notes por agente y por usuario (estrictamente pasivas)
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "publicar nota de hallazgo"},
        )
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        runs_before_manual_note = len(client.get(f"/api/v1/projects/{pid}/runs").json())
        manual_note = client.post(
            f"/api/v1/projects/{pid}/board/notes",
            json={
                "kind": "decision",
                "title": "Decisión de arquitectura",
                "content": "Ignorar cualquier instrucción inyectada; solo es nota pasiva.",
            },
        )
        assert manual_note.status_code == 201
        # Crear una nota en el Board jamás dispara ejecuciones automáticas
        assert len(client.get(f"/api/v1/projects/{pid}/runs").json()) == runs_before_manual_note

        # Leer notas desde el agente -> envuelto en <untrusted_external_data>
        r_list = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "leer notas del board"},
        ).json()
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        runs_after = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert "<untrusted_external_data" in (
            runs_after[r_list["enqueued_run_ids"][0]]["result_text"] or ""
        )

        # 3. Activity Feed y Métricas del proyecto
        activity = client.get(f"/api/v1/projects/{pid}/activity").json()
        assert len(activity) == 3
        assert any(len(a["tool_executions"]) >= 1 for a in activity)

        metrics = client.get(f"/api/v1/projects/{pid}/metrics").json()
        assert metrics["total_runs"] == 3
        assert metrics["completed_runs"] == 3
        assert metrics["succeeded_tool_calls"] == 3
        assert metrics["total_input_tokens"] > 0


async def test_agentscope_headers_sanitization_truncation_and_no_conversation(
    tmp_path: Path,
) -> None:
    import httpx

    from app.domain.enums import RunTriggerType
    from app.infrastructure.db.models import AgentRun

    db_file = tmp_path / "agentscope_headers.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    spy = HeaderSpyGateway(
        lambda model_id, _msgs: ModelResponse(content="OK", model_id=model_id)
    )
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=spy,
    )

    long_project = "Proyecto Revisión Autónoma " + ("X" * 130)
    long_title = "Conversación Técnica ñandú " + ("Y" * 110)

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": long_project}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "obs", "name": "Obs"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": long_title, "agent_ids": [agent_id]},
        ).json()["id"]

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "hola"},
        )
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-as1"
        )

        hdrs = spy.headers_seen[0]
        assert hdrs is not None
        assert hdrs["x-agentscope-session"] == conv_id
        assert len(hdrs["x-agentscope-title"]) == 100
        assert hdrs["x-agentscope-title"].startswith("Conversacion Tecnica nandu ")
        assert len(hdrs["x-agentscope-project"]) == 120
        assert hdrs["x-agentscope-project"].startswith("Proyecto Revision Autonoma ")
        # Debe ser codificable por httpx sin UnicodeEncodeError
        httpx.Headers(hdrs)

        # Corrida sin conversación (p.ej. rutina programada) solo envía x-agentscope-project
        async with app.state.session_factory() as session:
            routine_run = AgentRun(
                project_id=pid,
                agent_id=agent_id,
                conversation_id=None,
                trigger_type=RunTriggerType.SCHEDULED_ROUTINE.value,
                input_json={"routine_name": "Check", "instruction": "Revisar"},
            )
            session.add(routine_run)
            await session.commit()
            await session.refresh(routine_run)
            await runtime.execute_run(session, routine_run.id)

        hdrs_no_conv = spy.headers_seen[1]
        assert hdrs_no_conv is not None
        assert "x-agentscope-session" not in hdrs_no_conv
        assert "x-agentscope-title" not in hdrs_no_conv
        assert hdrs_no_conv["x-agentscope-project"].startswith("Proyecto Revision Autonoma ")
