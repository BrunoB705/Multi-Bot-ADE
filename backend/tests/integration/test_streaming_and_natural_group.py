from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_batch, run_worker_once
from tests.helpers import TEST_MASTER_KEY


class StreamingScriptedGateway:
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
        self.calls.append({"model_id": model_id, "messages": messages, "tools": tools})
        return await self._handler(model_id, messages, tools, None)

    async def stream_complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
        on_text_delta=None,
    ) -> ModelResponse:
        self.calls.append({"model_id": model_id, "messages": messages, "tools": tools})
        return await self._handler(model_id, messages, tools, on_text_delta)


async def test_natural_group_parallel_reply_limit_and_streaming(tmp_path: Path) -> None:
    """Verifica streaming de deltas, paralelismo sin eco, silencio natural y límite de replies=2."""
    db_file = tmp_path / "natural_group.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        default_max_agent_replies_per_turn=2,
        delta_flush_interval_ms=20,
    )
    app = create_app(settings_override=settings)

    parallel_started: list[str] = []
    fe_saw_be_during_parallel = {"value": False}

    async def _handler(model_id, messages, tools, on_text_delta) -> ModelResponse:
        sys_prompt = messages[0]["content"]
        last = messages[-1]
        if last["role"] == "tool":
            text = "Listo, consulté a backend."
            if on_text_delta:
                await on_text_delta(text)
            return ModelResponse(
                content=text,
                input_tokens=50,
                output_tokens=15,
                cached_input_tokens=30,
                ttft_ms=12,
                model_id=model_id,
            )

        if "(@backend)" in sys_prompt:
            parallel_started.append("backend")
            await asyncio.sleep(0.03)
            if "Respuesta breve de tu compañero @frontend" in messages[1]["content"]:
                text = "Sí, devolvemos `expires_at` en ISO UTC."
            else:
                text = "Propongo cookies HttpOnly con SameSite=Lax."
            if on_text_delta:
                await on_text_delta(text[:12])
                await on_text_delta(text[12:])
            return ModelResponse(
                content=text,
                input_tokens=100,
                output_tokens=20,
                cached_input_tokens=60,
                ttft_ms=15,
                model_id=model_id,
            )

        if "(@frontend)" in sys_prompt:
            parallel_started.append("frontend")
            await asyncio.sleep(0.03)
            full_prompt = "\n".join(str(m["content"]) for m in messages)
            if "Propongo cookies HttpOnly" in full_prompt:
                fe_saw_be_during_parallel["value"] = True
            text = "Desde UI conviene cookie HttpOnly para evitar XSS."
            if on_text_delta:
                await on_text_delta(text)
            return ModelResponse(
                content=text,
                input_tokens=100,
                output_tokens=20,
                cached_input_tokens=40,
                ttft_ms=18,
                model_id=model_id,
            )

        return ModelResponse(content="Ok", model_id=model_id)

    gw = StreamingScriptedGateway(_handler)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=gw,
        realtime_bus=app.state.realtime_bus,
    )

    deltas_captured: list[dict[str, Any]] = []

    async def _delta_listener() -> None:
        async for ev in app.state.realtime_bus.subscribe("ade_events", timeout_seconds=1.5):
            if ev is None:
                break
            if ev.get("event_type") == "message_delta":
                deltas_captured.append(ev)

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Natural Team"}).json()["id"]
        be_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "backend",
                "name": "Backend",
                "description": "APIs",
                "talker_model_id": "fast-be",
            },
        ).json()["id"]
        fe_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "frontend", "name": "Frontend", "description": "React"},
        ).json()["id"]

        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={
                "type": "group",
                "title": "Auth Design",
                "chat_mode": "natural",
                "instructions": "Definir auth segura",
                "agent_ids": [be_id, fe_id],
                "allow_agent_to_agent": True,
            },
        ).json()
        conv_id = conv["id"]
        assert conv["chat_mode"] == "natural"

        # 1. `@todos` dispara ambos agentes en paralelo sin eco ni Turn Director
        listener = asyncio.create_task(_delta_listener())
        await asyncio.sleep(0.02)

        post_res = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "@todos opinen sobre HttpOnly vs Bearer"},
        ).json()
        assert len(post_res["enqueued_run_ids"]) == 2
        assert post_res["routing_reason"] == "broadcast_mention"

        processed = await run_worker_batch(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="w-par",
            max_concurrency=4,
        )
        assert processed == 2
        # Confirmar que NO quedaron runs adicionales encolados (silencio natural por defecto)
        assert (
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime, worker_id="w-par"
            )
            is False
        )
        listener.cancel()

        assert fe_saw_be_during_parallel["value"] is False
        assert len(deltas_captured) >= 2
        # Métricas exponen cache_hit_ratio y avg_ttft_ms
        metrics = client.get(f"/api/v1/projects/{pid}/metrics").json()
        assert metrics["total_cached_input_tokens"] == 100
        assert metrics["cache_hit_ratio"] == 0.5
        assert metrics["avg_ttft_ms"] is not None

        # 2. Probar conversation.reply_to_agent: @frontend pregunta y @backend contesta corto
        msgs_now = client.get(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages"
        ).json()
        be_msg = next(m for m in msgs_now if m["sender_id"] == be_id)

        async def _reply_handler(model_id, messages, tools, on_text_delta) -> ModelResponse:
            sys_p = messages[0]["content"]
            if "(@frontend)" in sys_p:
                if messages[-1]["role"] == "tool":
                    return ModelResponse(content="", model_id=model_id)
                return ModelResponse(
                    content="",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_rep_1",
                            name="conversation.reply_to_agent",
                            arguments={
                                "message_id": be_msg["id"],
                                "text": "¿La cookie incluye `expires_at` en el body?",
                            },
                        )
                    ],
                    model_id=model_id,
                )
            return ModelResponse(
                content="Sí, devolvemos `expires_at` en ISO UTC.",
                model_id=model_id,
            )

        gw_reply = StreamingScriptedGateway(_reply_handler)
        runtime_reply = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            model_gateway_override=gw_reply,
        )
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "@frontend confirmá con backend el campo expires_at"},
        )
        # Turno 1: frontend llama reply_to_agent -> encola 1 turno breve de backend
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime_reply, worker_id="w-rep"
        )
        # Turno 2: backend responde usando su `talker_model_id` ("fast-be")
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime_reply, worker_id="w-rep"
        )
        # Turno 3: no hay más turnos encolados (cerró naturalmente)
        assert (
            await run_worker_once(
                session_factory=app.state.session_factory, runtime=runtime_reply, worker_id="w-rep"
            )
            is False
        )
        be_calls = [c for c in gw_reply.calls if "(@backend)" in c["messages"][0]["content"]]
        assert len(be_calls) == 1
        assert be_calls[0]["model_id"] == "fast-be"


async def test_room_memories_crud_and_agent_remember_tool(tmp_path: Path) -> None:
    db_file = tmp_path / "room_mem.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)

    async def _mem_handler(model_id, messages, tools, on_text_delta) -> ModelResponse:
        if messages[-1]["role"] == "tool":
            return ModelResponse(content="Guardado en la memoria de la sala.", model_id=model_id)
        return ModelResponse(
            content="",
            tool_calls=[
                ModelToolCall(
                    id="tc_rmem_1",
                    name="conversation.remember",
                    arguments={"content": "Decision: deploy en Fly.io región gru."},
                )
            ],
            model_id=model_id,
        )

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=StreamingScriptedGateway(_mem_handler),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Mem Room"}).json()["id"]
        aid = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "ops", "name": "Ops"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Ops", "agent_ids": [aid]},
        ).json()["id"]

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "Recordá que deployamos en Fly.io"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-mem"
        )

        mems = client.get(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/memories"
        ).json()
        assert len(mems) == 1
        assert "Fly.io" in mems[0]["content"]

        # Borrar vía API
        del_res = client.delete(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/memories/{mems[0]['id']}"
        )
        assert del_res.status_code == 204
        assert (
            client.get(f"/api/v1/projects/{pid}/conversations/{conv_id}/memories").json() == []
        )
