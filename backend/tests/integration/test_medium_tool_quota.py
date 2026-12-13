from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RiskLevel, ToolExecutionStatus
from app.infrastructure.db.models import AgentRun, BoardNote, ToolExecution
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class ScriptedGateway:
    """Gateway determinista: elige la respuesta según los resultados de tools ya recibidos."""

    def __init__(self, script: Callable[[str, list[dict[str, Any]]], ModelResponse]) -> None:
        self._script = script

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        return self._script(model_id, messages)


async def _tool_executions(session: AsyncSession, run_id: str) -> list[ToolExecution]:
    """Devuelve las ejecuciones de tools del run ordenadas por creación."""
    result = await session.execute(
        select(ToolExecution)
        .where(ToolExecution.run_id == run_id)
        .order_by(ToolExecution.created_at.asc())
    )
    return list(result.scalars().all())


async def test_medium_tool_quota_blocks_second_board_note(tmp_path: Path) -> None:
    db_file = tmp_path / "quota.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        max_medium_tool_calls_per_run=1,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        tool_results = [m for m in messages if m.get("role") == "tool"]
        if not tool_results:
            return ModelResponse(
                content="Publico la nota A en el tablero.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_nota_a",
                        name="board.post_note",
                        arguments={"kind": "progress", "title": "A", "content": "uno"},
                    )
                ],
                input_tokens=20,
                output_tokens=10,
                model_id=model_id,
            )
        if len(tool_results) == 1:
            return ModelResponse(
                content="Publico una segunda nota en el tablero.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_nota_b",
                        name="board.post_note",
                        arguments={"kind": "progress", "title": "B", "content": "dos"},
                    )
                ],
                input_tokens=20,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(content="Listo", input_tokens=10, output_tokens=5, model_id=model_id)

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=ScriptedGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Cuota tools medio"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "cuota", "name": "Cuota"},
        ).json()["id"]
        client.put(
            f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
            json={"tool_name": "board", "action_name": "post_note", "policy": "allow_auto"},
        )
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Cuota", "agent_ids": [agent_id]},
        ).json()["id"]

        enqueued = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "publicar dos notas en el tablero"},
        ).json()
        run_id = enqueued["enqueued_run_ids"][0]
        await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w1"
        )

        async with app.state.session_factory() as session:
            notes = (
                (await session.execute(select(BoardNote).where(BoardNote.project_id == pid)))
                .scalars()
                .all()
            )
            executions = await _tool_executions(session, run_id)
            run = await session.get(AgentRun, run_id)

            # La primera nota entra; la segunda la corta la cuota antes de crear nada.
            assert len(notes) == 1
            assert notes[0].title == "A"
            assert notes[0].content == "uno"

            succeeded = [
                e
                for e in executions
                if e.status == ToolExecutionStatus.SUCCEEDED.value
                and e.risk_level == RiskLevel.MEDIUM.value
            ]
            quota_failures = [
                e
                for e in executions
                if e.status == ToolExecutionStatus.FAILED.value
                and e.risk_level == RiskLevel.MEDIUM.value
                and (e.error_message or "").startswith("Cuota")
            ]
            assert len(succeeded) == 1
            assert len(quota_failures) == 1
            assert (
                quota_failures[0].error_message
                == "Cuota de herramientas de riesgo medio agotada para esta corrida (1)"
            )

            assert run is not None
            assert run.status == "completed"
            assert "quota_exceeded" in json.dumps(run.checkpoint_json, ensure_ascii=False)
