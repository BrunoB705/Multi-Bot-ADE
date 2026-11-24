from __future__ import annotations

import json
from pathlib import Path
from typing import Any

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
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class RecordingScriptedGateway:
    """Gateway determinista que registra los prompts exactos enviados por cada agente."""

    def __init__(self, handler) -> None:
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
        self.calls.append(
            {
                "model_id": model_id,
                "messages": messages,
                "tools": tools,
                "extra_headers": extra_headers,
            }
        )
        return self._handler(model_id, messages)


async def test_group_mentions_delegation_and_context_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "multi_agent.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        max_delegation_depth=2,
        max_runs_per_turn=5,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        last = messages[-1]
        if "@investigador" in sys_prompt:
            if last["role"] == "tool":
                return ModelResponse(
                    content=f"Delegación completada con éxito: {last['content']}",
                    model_id=model_id,
                )
            if "delegá" in last["content"].lower():
                return ModelResponse(
                    content="Voy a delegar el análisis de remediación a @operador.",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_del_1",
                            name="orchestrator.delegate_task",
                            arguments={
                                "target_agent_slug": "operador",
                                "objective": "Proponer plan de mitigación para incidente #12",
                                "relevant_facts": ["Timeout en webhook checkout-worker"],
                                "expected_output": "Lista de 2 acciones concretas",
                            },
                        )
                    ],
                    model_id=model_id,
                )
            return ModelResponse(content="Investigador listo.", model_id=model_id)

        if "@operador" in sys_prompt:
            return ModelResponse(
                content="Plan de mitigación: 1) pool limit, 2) circuit breaker.",
                model_id=model_id,
            )

        return ModelResponse(content="Ok", model_id=model_id)

    spy_gateway = RecordingScriptedGateway(_script)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=spy_gateway,
    )

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )

        project_id = client.post("/api/v1/projects", json={"name": "Equipo Multi-Bot"}).json()["id"]

        inv_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "slug": "investigador",
                "name": "Investigador",
                "system_instructions": "Instrucción privada del investigador.",
            },
        ).json()["id"]

        op_id = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "slug": "operador",
                "name": "Operador",
                "system_instructions": "Instrucción privada del operador.",
            },
        ).json()["id"]

        # Memorias privadas distintas + chat 1:1 privado del investigador
        client.put(
            f"/api/v1/projects/{project_id}/agents/{inv_id}/memory/secreto_inv",
            json={"content": "TOKEN_PRIVADO_INVESTIGADOR_XYZ"},
        )
        client.put(
            f"/api/v1/projects/{project_id}/agents/{op_id}/memory/regla_op",
            json={"content": "REGLA_PRIVADA_OPERADOR_ABC"},
        )
        direct_inv = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "1:1 Privado Inv", "agent_ids": [inv_id]},
        ).json()["id"]
        client.post(
            f"/api/v1/projects/{project_id}/conversations/{direct_inv}/messages",
            json={"content": "DATO_CONFIDENCIAL_1A1_INVESTIGADOR"},
        )
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        # Permiso explícito de delegación para investigador
        client.put(
            f"/api/v1/projects/{project_id}/agents/{inv_id}/permissions",
            json={
                "tool_name": "orchestrator",
                "action_name": "delegate_task",
                "policy": "allow_auto",
            },
        )

        # Crear sala grupal sin coordinador
        group_id = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={
                "type": "group",
                "title": "Sala Incidentes",
                "agent_ids": [inv_id, op_id],
            },
        ).json()["id"]

        # Mensaje sin mención -> 0 corridas
        no_mention = client.post(
            f"/api/v1/projects/{project_id}/conversations/{group_id}/messages",
            json={"content": "Mensaje general sin mención"},
        ).json()
        assert no_mention["enqueued_run_ids"] == []
        assert no_mention["routing_reason"] == "no_mention_or_coordinator"

        # Mención explícita solo a @investigador pidiendo delegar a @operador
        res = client.post(
            f"/api/v1/projects/{project_id}/conversations/{group_id}/messages",
            json={"content": "@investigador delegá la mitigación del incidente #12"},
        ).json()
        assert len(res["enqueued_run_ids"]) == 1
        assert res["routing_reason"] == "explicit_mention"
        parent_run_id = res["enqueued_run_ids"][0]

        # Paso 1: worker corre @investigador -> delega y pausa en awaiting_subrun
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        runs_mid = {
            r["id"]: r
            for r in client.get(f"/api/v1/projects/{project_id}/runs").json()
        }
        assert runs_mid[parent_run_id]["status"] == "awaiting_subrun"

        children = client.get(
            f"/api/v1/projects/{project_id}/runs/{parent_run_id}/children"
        ).json()
        assert len(children) == 1
        child_run_id = children[0]["id"]
        assert children[0]["agent_id"] == op_id
        assert children[0]["depth"] == 1

        # Paso 2: worker corre @operador -> completa y despierta al padre
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )
        # Paso 3: worker reanuda @investigador -> publica respuesta final verificada
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        # Verificar aislamiento estricto del prompt que recibió @operador
        op_calls = [c for c in spy_gateway.calls if "@operador" in c["messages"][0]["content"]]
        assert len(op_calls) == 1
        op_prompt_dump = json.dumps(op_calls[0]["messages"], ensure_ascii=False)
        assert "REGLA_PRIVADA_OPERADOR_ABC" in op_prompt_dump
        assert "delegation_context_packet" in op_prompt_dump
        assert "TOKEN_PRIVADO_INVESTIGADOR_XYZ" not in op_prompt_dump
        assert "DATO_CONFIDENCIAL_1A1_INVESTIGADOR" not in op_prompt_dump

        # Verificar que el padre finalizó y publicó resultado en el chat grupal
        runs_end = {
            r["id"]: r
            for r in client.get(f"/api/v1/projects/{project_id}/runs").json()
        }
        assert runs_end[parent_run_id]["status"] == "completed"
        assert runs_end[child_run_id]["status"] == "completed"

        group_msgs = client.get(
            f"/api/v1/projects/{project_id}/conversations/{group_id}/messages"
        ).json()
        result_msgs = [m for m in group_msgs if m["message_type"] == "result"]
        assert len(result_msgs) == 1
        assert "circuit breaker" in result_msgs[0]["content"]


async def test_delegation_cycle_detection_max_depth_and_child_failure(tmp_path: Path) -> None:
    db_file = tmp_path / "cycles.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        max_delegation_depth=2,
        max_runs_per_turn=6,
    )
    app = create_app(settings_override=settings)

    def _cycle_script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        last = messages[-1]
        if last["role"] == "tool":
            return ModelResponse(content=f"Recibido tool: {last['content']}", model_id=model_id)

        if "@bot_a" in sys_prompt:
            if "fallo" in last["content"].lower():
                return ModelResponse(
                    content="Delego a bot_fail.",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_fail",
                            name="orchestrator.delegate_task",
                            arguments={
                                "target_agent_slug": "bot_fail",
                                "objective": "Probar fallo",
                            },
                        )
                    ],
                    model_id=model_id,
                )
            return ModelResponse(
                content="Delego a bot_b.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_ab",
                        name="orchestrator.delegate_task",
                        arguments={"target_agent_slug": "bot_b", "objective": "Paso B"},
                    )
                ],
                model_id=model_id,
            )

        if "@bot_b" in sys_prompt:
            # Intenta provocar ciclo B -> A
            return ModelResponse(
                content="Intento devolver a bot_a.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_ba",
                        name="orchestrator.delegate_task",
                        arguments={"target_agent_slug": "bot_a", "objective": "Ciclo ilegal"},
                    )
                ],
                model_id=model_id,
            )

        if "@bot_fail" in sys_prompt:
            raise ModelGatewayError("Proveedor caído 503")

        return ModelResponse(content="Ok", model_id=model_id)

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=RecordingScriptedGateway(_cycle_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Anti-Ciclos"}).json()["id"]

        ids = {}
        for slug in ("bot_a", "bot_b", "bot_fail"):
            aid = client.post(
                f"/api/v1/projects/{pid}/agents",
                json={"slug": slug, "name": slug.upper()},
            ).json()["id"]
            ids[slug] = aid
            client.put(
                f"/api/v1/projects/{pid}/agents/{aid}/permissions",
                json={
                    "tool_name": "orchestrator",
                    "action_name": "delegate_task",
                    "policy": "allow_auto",
                },
            )

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "group", "title": "Ciclos", "agent_ids": list(ids.values())},
        ).json()["id"]

        # 1. Probar prevención de ciclo A -> B -> A
        r_cycle = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "@bot_a iniciar cadena"},
        ).json()
        run_a_id = r_cycle["enqueued_run_ids"][0]

        for _ in range(5):
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
            )

        children_a = client.get(f"/api/v1/projects/{pid}/runs/{run_a_id}/children").json()
        assert len(children_a) == 1
        run_b_id = children_a[0]["id"]
        # B no pudo crear un hijo circular hacia A
        assert client.get(f"/api/v1/projects/{pid}/runs/{run_b_id}/children").json() == []
        events_b = client.get(f"/api/v1/projects/{pid}/runs/{run_b_id}/events").json()
        assert any(
            e["event_type"] == "delegation_rejected"
            and "cycle_detected" in e["payload_json"].get("reason", "")
            for e in events_b
        )

        # 2. Probar que si el hijo falla, el padre despierta y termina sin colgarse
        r_fail = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "@bot_a probar fallo del hijo"},
        ).json()
        parent_fail_id = r_fail["enqueued_run_ids"][0]
        for _ in range(5):
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
            )

        runs_map = {r["id"]: r for r in client.get(f"/api/v1/projects/{pid}/runs").json()}
        assert runs_map[parent_fail_id]["status"] == "completed"
        assert "Proveedor caído 503" in (runs_map[parent_fail_id]["result_text"] or "")


async def test_delegation_max_depth_limit_enforced(tmp_path: Path) -> None:
    db_file = tmp_path / "depth.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        max_delegation_depth=2,
        max_runs_per_turn=10,
    )
    app = create_app(settings_override=settings)

    chain = {"bot_1": "bot_2", "bot_2": "bot_3", "bot_3": "bot_4"}

    def _depth_script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        if messages[-1]["role"] == "tool":
            return ModelResponse(content=f"Fin: {messages[-1]['content']}", model_id=model_id)
        for src, dst in chain.items():
            if f"@{src}" in sys_prompt:
                return ModelResponse(
                    content=f"Delego a {dst}",
                    tool_calls=[
                        ModelToolCall(
                            id=f"tc_{src}_{dst}",
                            name="orchestrator.delegate_task",
                            arguments={"target_agent_slug": dst, "objective": f"Ir a {dst}"},
                        )
                    ],
                    model_id=model_id,
                )
        return ModelResponse(content="Hoja", model_id=model_id)

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=RecordingScriptedGateway(_depth_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Profundidad"}).json()["id"]
        ids = {}
        for slug in ("bot_1", "bot_2", "bot_3", "bot_4"):
            aid = client.post(
                f"/api/v1/projects/{pid}/agents",
                json={"slug": slug, "name": slug.upper()},
            ).json()["id"]
            ids[slug] = aid
            client.put(
                f"/api/v1/projects/{pid}/agents/{aid}/permissions",
                json={
                    "tool_name": "orchestrator",
                    "action_name": "delegate_task",
                    "policy": "allow_auto",
                },
            )

        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "group", "title": "Cadena", "agent_ids": list(ids.values())},
        ).json()["id"]

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "@bot_1 iniciar"},
        )
        for _ in range(8):
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
            )

        runs = client.get(f"/api/v1/projects/{pid}/runs").json()
        depths = sorted(r["depth"] for r in runs)
        assert depths == [0, 1, 2]
        assert not any(r["agent_id"] == ids["bot_4"] for r in runs)

        run_depth_2 = next(r for r in runs if r["depth"] == 2)
        ev_d2 = client.get(f"/api/v1/projects/{pid}/runs/{run_depth_2['id']}/events").json()
        assert any(
            e["event_type"] == "delegation_rejected"
            and "max_depth_exceeded" in e["payload_json"].get("reason", "")
            for e in ev_d2
        )
