from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import RiskLevel
from app.infrastructure.llm.gateway import ModelGateway, ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import classify_shell_command_risk
from app.worker import run_worker_once

TEST_MASTER_KEY = "o7G4c3m8r2Q5x9V1b6N0k3L7p4T8w2Z5j1H6d9F0a4E="


class _ScriptedGateway(ModelGateway):
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[str] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 30.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.calls.append(model_id)
        return self._handler(model_id, messages)


def _init_sample_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "t@local.dev"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Commit inicial"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


def test_shell_command_risk_classifier() -> None:
    assert classify_shell_command_risk("git status") == RiskLevel.MEDIUM
    assert classify_shell_command_risk("pytest -q") == RiskLevel.MEDIUM
    assert classify_shell_command_risk("python script.py") == RiskLevel.HIGH
    assert classify_shell_command_risk("echo hi | sh") == RiskLevel.HIGH
    assert classify_shell_command_risk("rm -rf /") == RiskLevel.CRITICAL
    assert classify_shell_command_risk("git push --force origin main") == RiskLevel.CRITICAL


async def test_git_worktree_summary_merge_search_inbox_and_context_import(tmp_path: Path) -> None:
    sandbox_dir = tmp_path / "sandbox"
    repo_dir = sandbox_dir / "demo_repo"
    _init_sample_git_repo(repo_dir)

    db_file = tmp_path / "ideas.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        sys_p = str(messages[0].get("content", ""))
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if "(@coder)" in sys_p:
            if not tool_msgs:
                return ModelResponse(
                    content="Voy a crear feature.txt en mi worktree.",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_wt_write",
                            name="sandbox.write_file",
                            arguments={
                                "relative_path": "feature.txt",
                                "content": "nueva funcionalidad lista\n",
                            },
                        )
                    ],
                    model_id=model_id,
                )
            return ModelResponse(content="Listo, implementé feature.txt.", model_id=model_id)
        if "(@reviewer)" in sys_p:
            return ModelResponse(
                content="Revisado el cambio en feature.txt: APROBADO para QA.",
                model_id=model_id,
            )
        return ModelResponse(content="QA validó feature.txt sin problemas.", model_id=model_id)

    gw = _ScriptedGateway(_script)
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=gw,
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Proyecto Ideas"}).json()["id"]

        # 1. Anclar repo Git local
        attach_res = client.post(
            f"/api/v1/projects/{pid}/git/attach",
            json={"local_relative_path": "demo_repo", "default_branch": "main"},
        )
        assert attach_res.status_code == 200
        assert attach_res.json()["attached"] is True

        # Crear agentes con pack base habilitado
        coder_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "coder", "name": "Coder", "grant_default_tools": True},
        ).json()["id"]
        reviewer_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "reviewer", "name": "Reviewer", "grant_default_tools": True},
        ).json()["id"]
        qa_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "qa", "name": "QA", "grant_default_tools": True},
        ).json()["id"]

        # 2. Crear worktree aislado para @coder
        wt_res = client.post(
            f"/api/v1/projects/{pid}/git/worktrees",
            json={"agent_id": coder_id},
        )
        assert wt_res.status_code == 201
        wt_id = wt_res.json()["id"]
        assert wt_res.json()["branch_name"].startswith("ade/coder/")

        # 3. Reglas de handoff declarativas: coder -> reviewer (auto), reviewer -> qa (approval)
        r1 = client.post(
            f"/api/v1/projects/{pid}/handoff-rules",
            json={
                "name": "Coder a Reviewer",
                "source_agent_id": coder_id,
                "target_agent_id": reviewer_id,
                "condition_type": "always",
                "requires_approval": False,
            },
        )
        assert r1.status_code == 201
        r2 = client.post(
            f"/api/v1/projects/{pid}/handoff-rules",
            json={
                "name": "Reviewer a QA con aprobación",
                "source_agent_id": reviewer_id,
                "target_agent_id": qa_id,
                "condition_type": "approved",
                "requires_approval": True,
            },
        )
        assert r2.status_code == 201

        # 4. Crear sala grupal y correr @coder -> worktree summary + handoff a @reviewer
        conv1 = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={
                "type": "group",
                "title": "Sprint Feature",
                "agent_ids": [coder_id, reviewer_id, qa_id],
                "allow_agent_to_agent": True,
            },
        ).json()
        conv1_id = conv1["id"]

        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv1_id}/messages",
            json={"content": "@coder creá feature.txt"},
        )
        # Ejecuta @coder (escribe en worktree, genera resumen y dispara regla -> @reviewer)
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-1"
        )
        # Ejecuta @reviewer (responde APROBADO y crea aprobación pendiente para pasar a @qa)
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-2"
        )

        # Verificar resumen automático del worktree
        wt_list = client.get(f"/api/v1/projects/{pid}/git/worktrees").json()
        assert wt_list[0]["change_summary"] is not None
        assert "feature.txt" in wt_list[0]["files_changed"]
        # El archivo NO ensució la rama main todavía (aislamiento real!)
        assert not (repo_dir / "feature.txt").exists()

        # 5. Push device + Bandeja activa global (/api/v1/inbox)
        push_res = client.post(
            "/api/v1/push/register",
            json={"token": "ExponentPushToken[test-device-123]", "device_name": "iPhone Test"},
        )
        assert push_res.status_code == 201

        inbox = client.get("/api/v1/inbox").json()
        assert inbox["total_pending"] >= 1
        assert len(inbox["approvals"]) == 1
        assert inbox["approvals"][0]["tool_name"] == "handoff_rule"
        assert len(inbox["ready_worktrees"]) == 1

        # Aprobar el handoff -> encola @qa
        appr_id = inbox["approvals"][0]["id"]
        dec = client.post(
            f"/api/v1/projects/{pid}/approvals/{appr_id}/decide",
            json={"decision": "approved"},
        )
        assert dec.status_code == 200
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-3"
        )

        # Mergear worktree -> ahora feature.txt existe en main
        merge_res = client.post(
            f"/api/v1/projects/{pid}/git/worktrees/{wt_id}/merge",
            json={"commit_message": "Merge feature.txt"},
        )
        assert merge_res.status_code == 200
        assert merge_res.json()["merged"] is True
        assert (repo_dir / "feature.txt").exists()

        # 6. Llevar contexto de conv1 a conv2
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv1_id}/memories",
            json={"content": "Decisión clave: usar UUIDv7 en todas las tablas."},
        )
        conv2 = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={
                "type": "direct",
                "title": "Seguimiento QA",
                "agent_ids": [qa_id],
                "source_conversation_id": conv1_id,
            },
        ).json()
        mems_conv2 = client.get(
            f"/api/v1/projects/{pid}/conversations/{conv2['id']}/memories"
        ).json()
        assert any("Sprint Feature" in m["content"] for m in mems_conv2)

        # 7. Búsqueda global (Ctrl+K)
        search_res = client.get("/api/v1/search?q=UUIDv7").json()
        assert len(search_res["results"]) >= 1
        assert any(r["kind"] == "room_memory" for r in search_res["results"])
