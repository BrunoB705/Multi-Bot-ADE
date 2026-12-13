from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once

TEST_MASTER_KEY = "test-master-key-0123456789abcdef0123456789abcdef"


class ScriptedHybridGateway:
    def __init__(
        self,
        handler: Callable[[str, list[dict[str, Any]]], ModelResponse],
    ) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.calls.append({"model_id": model_id, "messages": messages, "tools": tools})
        return self._handler(model_id, messages)


async def test_hybrid_fluid_conversation_mentions_and_director(tmp_path: Path) -> None:
    """Verifica charla fluida de 6 turnos combinando @mención directa + Turn Director liviano."""
    db_file = tmp_path / "fluid_chat.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    turn_counter = {"coder": 0, "frontend": 0, "qa": 0, "director": 0}

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        # Llamada del Turn Director liviano
        if "Director de Turnos" in sys_prompt:
            turn_counter["director"] += 1
            step = turn_counter["director"]
            if step == 1:
                # Después de frontend (sin @), el Director le pasa la palabra a qa
                payload = {
                    "should_continue": True,
                    "next_agent_slug": "qa",
                    "reason": "QA debería validar casos borde del formulario",
                    "conversation_state": "ongoing",
                }
            elif step == 2:
                # Después de qa (sin @), el Director devuelve a coder para cerrar ajuste
                payload = {
                    "should_continue": True,
                    "next_agent_slug": "coder",
                    "reason": "Coder tiene que confirmar el ajuste de validación",
                    "conversation_state": "ongoing",
                }
            elif step == 3:
                # Después de coder (sin @), el Director cierra naturalmente
                payload = {
                    "should_continue": False,
                    "next_agent_slug": None,
                    "reason": "El equipo acordó el contrato y validaciones",
                    "conversation_state": "resolved",
                }
            else:
                payload = {
                    "should_continue": False,
                    "next_agent_slug": None,
                    "reason": "Listo",
                    "conversation_state": "resolved",
                }
            return ModelResponse(content=json.dumps(payload), model_id=model_id)

        if "(@coder)" in sys_prompt:
            turn_counter["coder"] += 1
            if turn_counter["coder"] == 1:
                # Turno 1: vía rápida por @mención directa a @frontend (NO llama al Director)
                return ModelResponse(
                    content=(
                        "Armé el endpoint `/api/v1/profile`. "
                        "@frontend ¿qué campos necesitás en el payload?"
                    ),
                    model_id=model_id,
                )
            if turn_counter["coder"] == 2:
                # Turno 4: @coder responde a @qa y menciona directo a @frontend
                return ModelResponse(
                    content=(
                        "Buen punto, agrego validación de email duplicado. "
                        "@frontend ¿mostramos el error inline?"
                    ),
                    model_id=model_id,
                )
            return ModelResponse(
                content="Perfecto, con eso quedamos alineados los tres y listo para implementar.",
                model_id=model_id,
            )

        if "(@frontend)" in sys_prompt:
            turn_counter["frontend"] += 1
            if turn_counter["frontend"] == 1:
                # Turno 2: responde SIN @mención -> dispara Turn Director #1 -> elige a qa
                return ModelResponse(
                    content=(
                        "Con `display_name`, `avatar_url` y `bio` "
                        "alcanza perfecto para el formulario."
                    ),
                    model_id=model_id,
                )
            # Turno 5: responde a coder mencionando a coder -> coder cierra -> Director #3 cierra
            return ModelResponse(
                content=(
                    "Sí, lo mostramos inline bajo el input de email. "
                    "@coder cerramos con este contrato."
                ),
                model_id=model_id,
            )

        if "(@qa)" in sys_prompt:
            turn_counter["qa"] += 1
            # Turno 3: responde SIN @mención -> dispara Turn Director #2 -> elige a coder
            return ModelResponse(
                content=(
                    "Ojo con el caso borde de email duplicado "
                    "y nombres con espacios al inicio."
                ),
                model_id=model_id,
            )

        return ModelResponse(content="Ok", model_id=model_id)

    gateway = ScriptedHybridGateway(_script)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=gateway,
    )

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        project_id = client.post("/api/v1/projects", json={"name": "Equipo Fluido"}).json()["id"]

        # Configurar modelo rápido dedicado para el Turn Director en el proyecto
        patch_proj = client.patch(
            f"/api/v1/projects/{project_id}",
            json={"turn_director_model_id": "gemini-2.5-flash-lite"},
        )
        assert patch_proj.status_code == 200
        assert patch_proj.json()["turn_director_model_id"] == "gemini-2.5-flash-lite"

        coder_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "coder", "name": "Coder", "description": "Backend API"},
        ).json()["id"]
        fe_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "frontend", "name": "Frontend", "description": "UI React"},
        ).json()["id"]
        qa_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "qa", "name": "QA", "description": "Testing y calidad"},
        ).json()["id"]

        conv = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={
                "type": "group",
                "title": "Diseño Perfil",
                "chat_mode": "guided_debate",
                "agent_ids": [coder_id, fe_id, qa_id],
                "allow_agent_to_agent": True,
                "max_agent_hops": 16,
            },
        ).json()
        assert conv["allow_agent_to_agent"] is True
        assert conv["max_agent_hops"] == 16
        conv_id = conv["id"]

        client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "@coder diseñemos el endpoint y formulario de perfil"},
        )

        # Ejecutar hasta que la conversación cierre naturalmente (deben ser 6 turnos de agentes)
        executed = 0
        for _ in range(12):
            did_work = await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
            )
            if not did_work:
                break
            executed += 1

        assert executed == 6
        assert turn_counter == {"coder": 3, "frontend": 2, "qa": 1, "director": 3}

        # Confirmar que el Turn Director usó el modelo rápido configurado en el proyecto
        director_calls = [
            c for c in gateway.calls if "Director de Turnos" in c["messages"][0]["content"]
        ]
        assert len(director_calls) == 3
        assert all(c["model_id"] == "gemini-2.5-flash-lite" for c in director_calls)

        # Confirmar 1 mensaje de usuario + 6 mensajes de agentes y sin aviso de corte forzado
        msgs = client.get(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages"
        ).json()
        agent_msgs = [m for m in msgs if m["sender_type"] == "agent"]
        assert len(agent_msgs) == 6
        assert not any(m["sender_type"] == "system" for m in msgs)

        # Verificar prompt caching: el system prompt de @coder es idéntico entre sus turnos
        # y no duplica "Otros agentes del proyecto"
        coder_sys_prompts = [
            c["messages"][0]["content"]
            for c in gateway.calls
            if "(@coder)" in c["messages"][0]["content"]
        ]
        assert len(coder_sys_prompts) == 3
        assert coder_sys_prompts[0] == coder_sys_prompts[1] == coder_sys_prompts[2]
        assert "Otros agentes del proyecto (slug):" not in coder_sys_prompts[0]


async def test_invite_agent_from_direct_chat_requires_approval(tmp_path: Path) -> None:
    """Verifica que conversation.invite_agent en 1:1 pide aprobación y promueve a grupal."""
    db_file = tmp_path / "invite_agent.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        last = messages[-1]
        if "Director de Turnos" in sys_prompt:
            return ModelResponse(
                content=json.dumps(
                    {
                        "should_continue": False,
                        "next_agent_slug": None,
                        "reason": "Cerrado",
                        "conversation_state": "resolved",
                    }
                ),
                model_id=model_id,
            )

        if "(@coder)" in sys_prompt:
            if last["role"] == "tool":
                data = json.loads(last["content"])
                if data.get("status") == "approved_and_added":
                    return ModelResponse(
                        content="¡Genial! @frontend ¿podés encargarte del botón y estado de carga?",
                        model_id=model_id,
                    )
                return ModelResponse(
                    content="Entendido, lo resuelvo yo solo sin sumar a frontend.",
                    model_id=model_id,
                )
            return ModelResponse(
                content="Esta parte es de UI, te pido permiso para sumar a frontend.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_inv_1",
                        name="conversation.invite_agent",
                        arguments={
                            "agent_slug": "frontend",
                            "reason": "La tarea requiere ajustar componentes React",
                            "handoff_message": "Revisar botón y estado de carga",
                        },
                    )
                ],
                model_id=model_id,
            )

        if "(@frontend)" in sys_prompt:
            return ModelResponse(
                content="Me sumo y me encargo del componente de carga ahora mismo.",
                model_id=model_id,
            )

        return ModelResponse(content="Ok", model_id=model_id)

    gateway = ScriptedHybridGateway(_script)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=gateway,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        project_id = client.post("/api/v1/projects", json={"name": "Invite Flow"}).json()["id"]
        coder_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "coder", "name": "Coder", "description": "Backend"},
        ).json()["id"]
        fe_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "frontend", "name": "Frontend", "description": "UI"},
        ).json()["id"]

        # Empezar en chat 1:1 solo con coder
        conv = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "1:1 Coder", "agent_ids": [coder_id]},
        ).json()
        conv_id = conv["id"]
        assert conv["type"] == "direct"

        client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "Necesito arreglar el botón de checkout en React"},
        )

        # Paso 1: coder llama a conversation.invite_agent y se pausa en awaiting_approval
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        approvals = client.get(
            f"/api/v1/projects/{project_id}/approvals?status=pending"
        ).json()
        assert len(approvals) == 1
        appr = approvals[0]
        assert appr["tool_name"] == "conversation"
        assert appr["action_name"] == "invite_agent"
        assert appr["redacted_args_json"]["agent_slug"] == "frontend"

        # Todavía sigue siendo 1:1 antes de aprobar
        convs_before = {
            c["id"]: c
            for c in client.get(f"/api/v1/projects/{project_id}/conversations").json()
        }
        assert convs_before[conv_id]["type"] == "direct"
        assert convs_before[conv_id]["participant_agent_ids"] == [coder_id]

        # Paso 2: usuario aprueba
        decide = client.post(
            f"/api/v1/projects/{project_id}/approvals/{appr['id']}/decide",
            json={"decision": "approved", "expected_args_sha256": appr["args_sha256"]},
        )
        assert decide.status_code == 200

        # Paso 3: coder reanuda -> suma a frontend, promueve a group, menciona a @frontend
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        # Paso 4: frontend responde automáticamente en la conversación promovida
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        convs_after = {
            c["id"]: c
            for c in client.get(f"/api/v1/projects/{project_id}/conversations").json()
        }
        assert convs_after[conv_id]["type"] == "group"
        assert convs_after[conv_id]["allow_agent_to_agent"] is True
        assert set(convs_after[conv_id]["participant_agent_ids"]) == {coder_id, fe_id}

        msgs = client.get(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages"
        ).json()
        assert any(
            m["sender_type"] == "system" and "@frontend se sumó" in m["content"]
            for m in msgs
        )
        assert any(m["sender_id"] == fe_id for m in msgs)


async def test_stop_chain_and_user_interruption(tmp_path: Path) -> None:
    """Verifica que stop-chain y un mensaje nuevo del usuario cancelan corridas activas."""
    db_file = tmp_path / "stop_chain.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        project_id = client.post("/api/v1/projects", json={"name": "Stop Flow"}).json()["id"]
        a1 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "coder", "name": "Coder"},
        ).json()["id"]
        a2 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "frontend", "name": "Frontend"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={
                "type": "group",
                "title": "Sala Stop",
                "agent_ids": [a1, a2],
                "allow_agent_to_agent": True,
            },
        ).json()["id"]

        # 1. Enviar mensaje -> queda run encolado -> llamar stop-chain lo cancela
        r1 = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "@coder arrancá"},
        ).json()
        run1_id = r1["enqueued_run_ids"][0]

        stop_res = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/stop-chain"
        )
        assert stop_res.status_code == 200
        assert run1_id in stop_res.json()["cancelled_run_ids"]

        # 2. Nuevo mensaje mientras hay otro run encolado -> interrupción limpia
        r2 = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "@coder tarea vieja"},
        ).json()
        run2_id = r2["enqueued_run_ids"][0]

        r3 = client.post(
            f"/api/v1/projects/{project_id}/conversations/{conv_id}/messages",
            json={"content": "@frontend cambiemos de plan"},
        ).json()
        run3_id = r3["enqueued_run_ids"][0]

        runs_by_id = {
            r["id"]: r for r in client.get(f"/api/v1/projects/{project_id}/runs").json()
        }
        assert runs_by_id[run2_id]["status"] == "cancelled"
        assert runs_by_id[run3_id]["status"] == "queued"
