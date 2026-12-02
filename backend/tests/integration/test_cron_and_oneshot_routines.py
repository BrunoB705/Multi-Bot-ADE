from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RunStatus
from app.infrastructure.db.models import AgentRun, Routine
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.runtime.scheduler import compute_next_run_at, trigger_routine
from tests.helpers import TEST_MASTER_KEY


class _ScriptedRoutineToolGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        del messages, tools, timeout_seconds, extra_headers
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=[
                    ModelToolCall(
                        id="tc-once",
                        name="routines.schedule_once",
                        arguments={
                            "name": "Check CI post-deploy",
                            "instruction": "Verificar que el pipeline terminó verde.",
                            "in_minutes": 10,
                        },
                    )
                ],
                model_id=model_id,
            )
        return ModelResponse(content="Seguimiento programado en 10 minutos.", model_id=model_id)


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "cron_routines.db"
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
async def test_cron_timezone_oneshot_and_agent_tool(tmp_path: Path) -> None:
    # 1. Cron en timezone America/Argentina/Buenos_Aires (UTC-3):
    # 09:00 local == 12:00 UTC. Partiendo de 2026-12-01T11:30Z (08:30 local) -> 12:00Z
    base = datetime(2026, 12, 1, 11, 30, tzinfo=UTC)
    nxt = compute_next_run_at(
        schedule_type="cron",
        interval_minutes=60,
        cron_expression="0 9 * * 1-5",
        timezone_name="America/Argentina/Buenos_Aires",
        run_at=None,
        now=base,
    )
    assert nxt.hour == 12 and nxt.minute == 0

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Cron & OneShot"}).json()["id"]
        agent = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "monitor", "name": "Monitor"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Ops", "agent_ids": [agent["id"]]},
        ).json()

        # Preview cron válido e inválido
        ok_prev = client.post(
            "/api/v1/routines/global/preview-cron",
            json={"cron_expression": "0 9 * * 1-5", "timezone": "America/Argentina/Buenos_Aires"},
        )
        assert ok_prev.status_code == 200
        assert len(ok_prev.json()["next_runs"]) == 3

        bad_prev = client.post(
            "/api/v1/routines/global/preview-cron",
            json={"cron_expression": "invalid cron", "timezone": "UTC"},
        )
        assert bad_prev.status_code == 400

        # Crear rutina cron por API
        cron_res = client.post(
            f"/api/v1/projects/{pid}/routines",
            json={
                "agent_id": agent["id"],
                "name": "Resumen Matinal",
                "instruction": "Revisar métricas del día.",
                "schedule_type": "cron",
                "cron_expression": "0 9 * * 1-5",
                "timezone": "America/Argentina/Buenos_Aires",
            },
        )
        assert cron_res.status_code == 201
        assert cron_res.json()["schedule_type"] == "cron"
        assert cron_res.json()["timezone"] == "America/Argentina/Buenos_Aires"

        # Crear rutina one-shot y verificar que se auto-deshabilita al dispararse
        future_at = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
        once_res = client.post(
            f"/api/v1/projects/{pid}/routines",
            json={
                "agent_id": agent["id"],
                "name": "OneShot",
                "instruction": "Verificar deploy.",
                "schedule_type": "once",
                "run_at": future_at,
            },
        )
        assert once_res.status_code == 201
        once_id = once_res.json()["id"]
        assert once_res.json()["disable_after_run"] is True

        async with app.state.session_factory() as session:
            r_obj = await session.get(Routine, once_id)
            assert r_obj is not None
            await trigger_routine(session, r_obj)
            await session.commit()
            await session.refresh(r_obj)
            assert r_obj.is_enabled is False

        # Tool `routines.schedule_once` desde AgentRuntime
        async with app.state.session_factory() as session:
            run = AgentRun(
                project_id=pid,
                agent_id=agent["id"],
                conversation_id=conv["id"],
                status=RunStatus.QUEUED.value,
                trigger_type="user_message",
            )
            session.add(run)
            await session.commit()
            run_id = run.id

        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(app.state.settings.master_key),
            model_gateway_override=_ScriptedRoutineToolGateway(),
        )
        async with app.state.session_factory() as run_session:
            done = await runtime.execute_run(run_session, run_id)
        assert done.status == RunStatus.COMPLETED.value

        all_routines = client.get(f"/api/v1/projects/{pid}/routines").json()
        created_by_tool = [r for r in all_routines if r["name"] == "Check CI post-deploy"]
        assert len(created_by_tool) == 1
        assert created_by_tool[0]["schedule_type"] == "once"
        assert created_by_tool[0]["is_enabled"] is True
