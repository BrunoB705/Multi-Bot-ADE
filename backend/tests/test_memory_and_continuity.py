from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    MemoryEntrySource,
    MemoryEntryStatus,
    MessageSenderType,
    MessageType,
    RunStatus,
    RunTriggerType,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentRun,
    Conversation,
    ExecutionEvent,
    Message,
)
from app.infrastructure.llm.gateway import (
    ModelGatewayError,
    ModelResponse,
    ModelToolCall,
)
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class RecordingGateway:
    """Gateway determinista que registra llamadas y delega la respuesta en un callback."""

    def __init__(self, handler: Callable[[str, list[dict[str, Any]]], ModelResponse]) -> None:
        self._handler = handler
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.calls.append((model_id, messages))
        return self._handler(model_id, messages)


async def test_recent_window_returns_latest_messages_in_order(tmp_path: Path) -> None:
    db_file = tmp_path / "recent_window.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        conversation_recent_messages_limit=5,
        conversation_summary_batch_size=100,
    )
    app = create_app(settings_override=settings)
    gateway = RecordingGateway(
        lambda model_id, _msgs: ModelResponse(
            content="Recibido", input_tokens=10, output_tokens=5, model_id=model_id
        )
    )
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
        pid = client.post("/api/v1/projects", json={"name": "Ventana reciente"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "bot", "name": "Bot"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Largo", "agent_ids": [agent_id]},
        ).json()["id"]

        base_time = utcnow() - timedelta(minutes=60)
        async with app.state.session_factory() as session:
            for idx in range(1, 21):
                session.add(
                    Message(
                        conversation_id=conv_id,
                        sender_type=MessageSenderType.USER.value,
                        message_type=MessageType.CHAT.value,
                        content=f"Mensaje #{idx}",
                        created_at=base_time + timedelta(seconds=idx),
                    )
                )
            session.add(
                Message(
                    conversation_id=conv_id,
                    sender_type=MessageSenderType.AGENT.value,
                    sender_id=agent_id,
                    message_type=MessageType.PROGRESS_ACK.value,
                    content="Pensando...",
                    created_at=base_time + timedelta(seconds=21),
                )
            )
            await session.commit()

        enqueued = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Mensaje final #21"},
        ).json()
        assert len(enqueued["enqueued_run_ids"]) == 1

        processed = await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-window",
        )
        assert processed is True
        assert len(gateway.calls) == 1
        sent_messages = gateway.calls[0][1]
        non_system_contents = [
            m["content"]
            for m in sent_messages
            if m["role"] != "system" and not str(m["content"]).startswith("<room_context>")
        ]
        assert non_system_contents == [
            "Mensaje #17",
            "Mensaje #18",
            "Mensaje #19",
            "Mensaje #20",
            "Mensaje final #21",
        ]


async def test_incremental_compaction_triggers_persists_and_compacts_incrementally(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "compaction.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        conversation_recent_messages_limit=4,
        conversation_summary_batch_size=3,
        conversation_summary_max_chars=500,
    )
    app = create_app(settings_override=settings)

    compaction_models: list[str] = []
    compaction_prompts: list[str] = []

    def _handler(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_prompt = str(messages[0].get("content", ""))
        if "Compactá el historial previo" in sys_prompt:
            compaction_models.append(model_id)
            compaction_prompts.append(str(messages[1].get("content", "")))
            if len(compaction_prompts) == 1:
                return ModelResponse(
                    content="Resumen v1: se decidió usar Postgres y deploy en Fly.",
                    input_tokens=15,
                    output_tokens=10,
                    model_id=model_id,
                )
            return ModelResponse(
                content="Resumen v2: Postgres + Fly + tests e2e acordados.",
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(
            content="OK turno", input_tokens=10, output_tokens=5, model_id=model_id
        )

    gateway = RecordingGateway(_handler)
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
        pid = client.post("/api/v1/projects", json={"name": "Compactación"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "bot",
                "name": "Bot",
                "model_id": "reasoner-pro",
                "talker_model_id": "talker-mini",
            },
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Arquitectura", "agent_ids": [agent_id]},
        ).json()["id"]

        base_time = utcnow() - timedelta(minutes=30)
        async with app.state.session_factory() as session:
            for idx in range(1, 7):
                session.add(
                    Message(
                        conversation_id=conv_id,
                        sender_type=MessageSenderType.USER.value,
                        message_type=MessageType.CHAT.value,
                        content=f"Antiguo #{idx}",
                        created_at=base_time + timedelta(seconds=idx),
                    )
                )
            await session.commit()

        # Mensaje #7 deja 3 mensajes antiguos (1..3) fuera de la ventana de 4 (4..7)
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Reciente #7"},
        )
        # Turno 1: responde SIN bloquearse compactando y encola job `compact_conversation`
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-comp-1",
        )
        assert compaction_models == []
        # Job en background ejecuta la compactación usando `talker-mini`
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-comp-bg-1",
        )

        assert compaction_models == ["talker-mini"]
        assert "Antiguo #1" in compaction_prompts[0]
        assert "Antiguo #3" in compaction_prompts[0]

        # Verifica persistencia en Conversation y evento conversation_compacted
        conv_out = client.get(f"/api/v1/projects/{pid}/conversations").json()[0]
        assert conv_out["summary_text"] == "Resumen v1: se decidió usar Postgres y deploy en Fly."
        assert conv_out["summary_through_message_id"] is not None

        async with app.state.session_factory() as session:
            ev_types = (
                await session.execute(
                    select(ExecutionEvent.event_type).where(
                        ExecutionEvent.event_type == "conversation_compacted"
                    )
                )
            ).scalars().all()
            assert len(ev_types) == 1

            # Agrego 3 mensajes más (#8, #9, #10 -> + la respuesta "OK turno" anterior ya hay >3)
            for idx in range(8, 11):
                session.add(
                    Message(
                        conversation_id=conv_id,
                        sender_type=MessageSenderType.USER.value,
                        message_type=MessageType.CHAT.value,
                        content=f"Nuevo #{idx}",
                        created_at=utcnow() + timedelta(seconds=idx),
                    )
                )
            await session.commit()

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Ultimo #11"},
        )
        # Turno 2 recibe el Resumen v1 en <room_context> (preservando system inmutable)
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-comp-2",
        )
        main_calls = [c for c in gateway.calls if "Compactá el historial" not in c[1][0]["content"]]
        assert "Resumen v1: se decidió usar Postgres" in main_calls[-1][1][1]["content"]

        # Job en background v2 compacta incrementalmente sobre Resumen v1
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-comp-bg-2",
        )

        assert len(compaction_prompts) == 2
        assert "Resumen previo:\nResumen v1" in compaction_prompts[1]
        assert "Antiguo #1" not in compaction_prompts[1]
        assert "Antiguo #4" in compaction_prompts[0]
        assert "Antiguo #5" in compaction_prompts[1]


async def test_compaction_fallback_to_extractive_on_gateway_error(tmp_path: Path) -> None:
    db_file = tmp_path / "fallback.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        conversation_recent_messages_limit=2,
        conversation_summary_batch_size=2,
        conversation_summary_max_chars=400,
    )
    app = create_app(settings_override=settings)

    def _handler(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        if "Compactá el historial previo" in str(messages[0].get("content", "")):
            raise ModelGatewayError("Fallo temporal en compactación")
        return ModelResponse(
            content="Respuesta normal", input_tokens=8, output_tokens=4, model_id=model_id
        )

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=RecordingGateway(_handler),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Fallback"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "bot", "name": "Bot"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        base_time = utcnow() - timedelta(minutes=10)
        async with app.state.session_factory() as session:
            for idx in range(1, 4):
                session.add(
                    Message(
                        conversation_id=conv_id,
                        sender_type=MessageSenderType.USER.value,
                        message_type=MessageType.CHAT.value,
                        content=f"Dato viejo #{idx}",
                        created_at=base_time + timedelta(seconds=idx),
                    )
                )
            await session.commit()

        enq = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Pregunta reciente"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-fb",
        )
        # Job en background ejecuta compactación y cae al fallback extractivo ante error LLM
        assert await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-fb-bg",
        )

        async with app.state.session_factory() as session:
            run = await session.get(AgentRun, enq["enqueued_run_ids"][0])
            conv = await session.get(Conversation, conv_id)
            assert run is not None and run.status == RunStatus.COMPLETED.value
            assert conv is not None and conv.summary_text is not None
            assert "Dato viejo #1" in conv.summary_text


async def test_delegated_run_isolates_parent_summary_and_memory(tmp_path: Path) -> None:
    db_file = tmp_path / "isolation.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    gateway = RecordingGateway(
        lambda model_id, _msgs: ModelResponse(
            content="Subtarea lista", input_tokens=10, output_tokens=5, model_id=model_id
        )
    )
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
        pid = client.post("/api/v1/projects", json={"name": "Aislamiento"}).json()["id"]
        parent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "padre", "name": "Padre"},
        ).json()["id"]
        child_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "hijo", "name": "Hijo"},
        ).json()["id"]
        client.put(
            f"/api/v1/projects/{pid}/agents/{parent_id}/memory/secreto_padre",
            json={"content": "NO_FILTRAR_AL_HIJO"},
        )
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Padre", "agent_ids": [parent_id]},
        ).json()["id"]

        async with app.state.session_factory() as session:
            conv = await session.get(Conversation, conv_id)
            assert conv is not None
            conv.summary_text = "RESUMEN_PRIVADO_DEL_PADRE"
            child_run = AgentRun(
                project_id=pid,
                agent_id=child_id,
                conversation_id=conv_id,
                trigger_type=RunTriggerType.DELEGATION.value,
                depth=1,
                input_json={
                    "delegated_by_slug": "padre",
                    "context_packet": {"objective": "Revisar logs", "relevant_facts": ["ok"]},
                },
            )
            session.add(child_run)
            await session.commit()
            await session.refresh(child_run)
            await runtime.execute_run(session, child_run.id)
        assert len(gateway.calls) == 1
        sent_system = gateway.calls[0][1][0]["content"]
        assert "NO_FILTRAR_AL_HIJO" not in sent_system
        assert "RESUMEN_PRIVADO_DEL_PADRE" not in sent_system


async def test_memory_propose_fact_permissions_pending_approval_reject_and_caps(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "memory_proposals.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        agent_memory_max_pending_proposals=1,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            return ModelResponse(
                content=f"Resultado: {tool_msgs[-1]['content']}",
                input_tokens=10,
                output_tokens=5,
                model_id=model_id,
            )
        last_user = str(messages[-1].get("content", ""))
        if "proponer deploy" in last_user:
            return ModelResponse(
                content="Propongo guardar el target de deploy.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_mem_1",
                        name="memory.propose_fact",
                        arguments={"key": "deploy_target", "content": "Usa Fly.io"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        if "sobrescribir deploy" in last_user:
            return ModelResponse(
                content="Intento actualizar deploy_target.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_mem_2",
                        name="memory.propose_fact",
                        arguments={"key": "deploy_target", "content": "Cambiar a Heroku"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        if "proponer nota" in last_user:
            return ModelResponse(
                content="Propongo temp_note.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_mem_3",
                        name="memory.propose_fact",
                        arguments={"key": "temp_note", "content": "Temporal"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        if "proponer extra" in last_user:
            return ModelResponse(
                content="Propongo extra_note.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_mem_4",
                        name="memory.propose_fact",
                        arguments={"key": "extra_note", "content": "Excede tope"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(
            content="Sin propuesta", input_tokens=10, output_tokens=5, model_id=model_id
        )

    gateway = RecordingGateway(_script)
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
        pid = client.post("/api/v1/projects", json={"name": "Propuestas"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "ops", "name": "Ops"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Ops Chat", "agent_ids": [agent_id]},
        ).json()["id"]

        # 1. Sin permiso: memory.propose_fact queda denegada
        r1 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "proponer deploy"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m1"
        )
        async with app.state.session_factory() as session:
            run1 = await session.get(AgentRun, r1["enqueued_run_ids"][0])
            assert run1 is not None and "permission_denied" in (run1.result_text or "")

        # 2. Otorgamos permiso y propone deploy_target -> queda pending y NO entra en prompt
        client.put(
            f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
            json={"tool_name": "memory", "action_name": "propose_fact", "policy": "allow_auto"},
        )
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "proponer deploy"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m2"
        )

        pending_list = client.get(f"/api/v1/projects/{pid}/agents/memory/pending").json()
        assert len(pending_list) == 1
        assert pending_list[0]["key"] == "deploy_target"
        assert pending_list[0]["status"] == MemoryEntryStatus.PENDING.value
        assert pending_list[0]["source"] == MemoryEntrySource.AGENT_PROPOSAL.value

        # Mientras está pendiente, no debe aparecer en el system prompt del siguiente turno
        gateway.calls.clear()
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "hola"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m3"
        )
        assert "Usa Fly.io" not in gateway.calls[0][1][0]["content"]

        # 3. El usuario edita y aprueba deploy_target -> se vuelve activo en el prompt
        approved = client.post(
            f"/api/v1/projects/{pid}/agents/{agent_id}/memory/deploy_target/approve",
            json={"content": "Usa Fly.io en gru"},
        ).json()
        assert approved["status"] == MemoryEntryStatus.APPROVED.value
        assert approved["content"] == "Usa Fly.io en gru"
        assert client.get(f"/api/v1/projects/{pid}/agents/memory/pending").json() == []

        gateway.calls.clear()
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "sobrescribir deploy"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m4"
        )
        # El bloque <room_context> sí incluye el hecho aprobado (y system sigue inmutable)
        assert "- deploy_target: Usa Fly.io en gru" in gateway.calls[0][1][1]["content"]
        assert "Usa Fly.io en gru" not in gateway.calls[0][1][0]["content"]
        # Y la propuesta sobre una clave ya aprobada no la sobrescribe
        after_overwrite = client.get(
            f"/api/v1/projects/{pid}/agents/{agent_id}/memory?status=approved"
        ).json()
        assert after_overwrite[0]["content"] == "Usa Fly.io en gru"

        # 4. Rechazo de aprobada -> 409; crear temp_note, tope=1 bloquea extra_note, reject borra
        rej_approved = client.post(
            f"/api/v1/projects/{pid}/agents/{agent_id}/memory/deploy_target/reject"
        )
        assert rej_approved.status_code == 409

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "proponer nota"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m5"
        )

        r_cap = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "proponer extra"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-m6"
        )
        async with app.state.session_factory() as session:
            run_cap = await session.get(AgentRun, r_cap["enqueued_run_ids"][0])
            assert run_cap is not None and "Límite de propuestas" in (run_cap.result_text or "")

        rej_pending = client.post(
            f"/api/v1/projects/{pid}/agents/{agent_id}/memory/temp_note/reject"
        )
        assert rej_pending.status_code == 204
        assert client.get(f"/api/v1/projects/{pid}/agents/memory/pending").json() == []
