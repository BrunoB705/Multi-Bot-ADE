from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RunStatus
from app.infrastructure.db.models import AgentProfile, AgentRun
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.context_builder import build_agent_context
from app.runtime.runner import AgentRuntime
from tests.helpers import TEST_MASTER_KEY


class _ScriptedSkillsGateway:
    def __init__(self) -> None:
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
        del timeout_seconds, extra_headers
        self.calls.append({"messages": messages, "tools": tools})
        idx = len(self.calls)
        if idx == 1:
            return ModelResponse(
                content="",
                tool_calls=[ModelToolCall(id="tc-1", name="skills.list", arguments={})],
                model_id=model_id,
            )
        if idx == 2:
            return ModelResponse(
                content="",
                tool_calls=[
                    ModelToolCall(id="tc-2", name="skills.load", arguments={"slug": "sql-tuning"})
                ],
                model_id=model_id,
            )
        return ModelResponse(content="Skill aplicada correctamente.", model_id=model_id)


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "skills.db"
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
async def test_skills_import_link_context_and_runtime_tools(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    requested_urls: list[str] = []

    def _mock_github(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if str(request.url) == "https://raw.githubusercontent.com/org/repo/main/skills/REVIEW.md":
            return httpx.Response(
                200,
                text=(
                    "---\n"
                    "slug: code-review\n"
                    "name: Code Review Estricto\n"
                    "description: Revisar seguridad y tests antes de aprobar PRs.\n"
                    "---\n\n"
                    "# Checklist\n1. Revisar SQLi y auth."
                ),
            )
        return httpx.Response(404)

    app.state.provider_http_transport = httpx.MockTransport(_mock_github)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Proyecto Skills"}).json()["id"]
        agent = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "reviewer", "name": "Reviewer"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Sala", "agent_ids": [agent["id"]]},
        ).json()

        # 1. Importar desde URL GitHub (blob -> raw)
        imp_res = client.post(
            f"/api/v1/projects/{pid}/skills/import",
            json={"url": "https://github.com/org/repo/blob/main/skills/REVIEW.md"},
        )
        assert imp_res.status_code == 201
        sk_always = imp_res.json()
        assert sk_always["slug"] == "code-review"
        assert sk_always["source_type"] == "github"
        assert "raw.githubusercontent.com" in requested_urls[0]

        # 2. Crear skill manual para carga bajo demanda
        man_res = client.post(
            f"/api/v1/projects/{pid}/skills",
            json={
                "slug": "sql-tuning",
                "name": "SQL Tuning",
                "description": "Optimizar índices y EXPLAIN ANALYZE.",
                "content_md": "## Regla SQL\nUsar índices compuestos cuando aplique.",
                "is_global": True,
            },
        )
        assert man_res.status_code == 201
        sk_ondemand = man_res.json()
        assert sk_ondemand["project_id"] is None

        # Bloqueo de path traversal en importación desde sandbox
        trav_res = client.post(
            f"/api/v1/projects/{pid}/skills/import",
            json={"sandbox_path": "../../etc/passwd"},
        )
        assert trav_res.status_code == 400

        # 3. Vincular al agente: one always, one on_demand
        link1 = client.put(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/skills/{sk_always['id']}",
            json={"load_mode": "always"},
        )
        assert link1.status_code == 200
        link2 = client.put(
            f"/api/v1/projects/{pid}/agents/{agent['id']}/skills/{sk_ondemand['id']}",
            json={"load_mode": "on_demand"},
        )
        assert link2.status_code == 200

        listed = client.get(f"/api/v1/projects/{pid}/agents/{agent['id']}/skills").json()
        assert {item["slug"]: item["load_mode"] for item in listed} == {
            "code-review": "always",
            "sql-tuning": "on_demand",
        }

        # 4. Verificar build_agent_context + ejecución de skills.list / skills.load en runtime
        async with app.state.session_factory() as session:
            ag_row = await session.get(AgentProfile, agent["id"])
            assert ag_row is not None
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

            built = await build_agent_context(
                session, agent=ag_row, run=run, settings=app.state.settings
            )
            ctx_blob = json.dumps(built.messages, ensure_ascii=False)
            assert "<agent_skills>" in ctx_blob
            assert "Revisar SQLi y auth." in ctx_blob
            assert "`sql-tuning`" in ctx_blob
            assert "EXPLAIN ANALYZE" in ctx_blob
            assert "Usar índices compuestos cuando aplique." not in ctx_blob

        gateway = _ScriptedSkillsGateway()
        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(app.state.settings.master_key),
            model_gateway_override=gateway,
        )
        async with app.state.session_factory() as run_session:
            done_run = await runtime.execute_run(run_session, run_id)
        assert done_run.status == RunStatus.COMPLETED.value
        assert len(gateway.calls) == 3
        tool_names = [t["function"]["name"] for t in (gateway.calls[0]["tools"] or [])]
        assert "skills.list" in tool_names
        assert "skills.load" in tool_names
        last_tool_msg = gateway.calls[2]["messages"][-1]["content"]
        assert "Usar índices compuestos cuando aplique." in last_tool_msg
