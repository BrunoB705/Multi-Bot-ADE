from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.domain.enums import CodingTaskStatus, CodingTestStatus, RunStatus, RunTriggerType
from app.infrastructure.db.models import AgentRun, CodingTask, CodingTaskTurn, JobQueueItem
from app.runtime.coder_runtime import execute_prepare_coding_task

TEST_MASTER_KEY = "o7G4c3m8r2Q5x9V1b6N0k3L7p4T8w2Z5j1H6d9F0a4E="


def _make_app(settings: Settings) -> Any:
    os.environ.setdefault("ADE_MASTER_KEY", TEST_MASTER_KEY)
    from app.main import create_app

    return create_app(settings_override=settings)


def _init_git_repo(repo_dir: Path, branch: str = "main") -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "tester@local.dev"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text("# Mi App\n", encoding="utf-8")
    (repo_dir / "pyproject.toml").write_text(
        '[project]\nname = "mi-app"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (repo_dir / "tests").mkdir(exist_ok=True)
    (repo_dir / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert 1 == 1\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Commit inicial"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    return repo_dir


def _make_settings(tmp_path: Path, *, host_projects_dir: Path | None) -> Settings:
    db_file = tmp_path / "coder_api.db"
    return Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox_root",
        host_projects_dir=host_projects_dir,
        coder_bootstrap_timeout_seconds=30.0,
        coder_test_timeout_seconds=30.0,
    )


def _login_and_seed_project(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@local.ade", "password": "secret-password-123"},
    )
    assert login.status_code == 200
    pid = client.post("/api/v1/projects", json={"name": "Proyecto Coder API"}).json()["id"]

    http_prov = client.post(
        f"/api/v1/projects/{pid}/providers",
        json={
            "name": "OpenAI HTTP",
            "provider_type": "openai_compatible",
            "base_url": "http://localhost:11434/v1",
        },
    ).json()["id"]
    cli_prov_resp = client.post(
        f"/api/v1/projects/{pid}/providers",
        json={
            "name": "OpenCode CLI",
            "provider_type": "opencode_cli",
            "base_url": "http://127.0.0.1:4096",
        },
    )
    assert cli_prov_resp.status_code == 201, cli_prov_resp.text
    cli_prov = cli_prov_resp.json()["id"]

    http_agent = client.post(
        f"/api/v1/projects/{pid}/agents",
        json={
            "slug": "http-bot",
            "name": "HTTP Bot",
            "provider_connection_id": http_prov,
            "model_id": "gpt-4o",
        },
    ).json()["id"]
    cli_agent = client.post(
        f"/api/v1/projects/{pid}/agents",
        json={
            "slug": "coder",
            "name": "Coder",
            "provider_connection_id": cli_prov,
            "model_id": "openai/gpt-5",
            "config_json": {"role": "coder", "reasoning_effort": "medium"},
        },
    ).json()["id"]
    qa_cli_agent = client.post(
        f"/api/v1/projects/{pid}/agents",
        json={
            "slug": "qa",
            "name": "QA",
            "provider_connection_id": cli_prov,
            "model_id": "openai/gpt-5",
            "config_json": {"role": "qa", "reasoning_effort": "low"},
        },
    ).json()["id"]

    return {
        "project_id": pid,
        "http_provider_id": http_prov,
        "cli_provider_id": cli_prov,
        "http_agent_id": http_agent,
        "cli_agent_id": cli_agent,
        "qa_cli_agent_id": qa_cli_agent,
    }


def test_coder_api_local_repos_unconfigured_and_config_upsert(tmp_path: Path) -> None:
    app_unset = _make_app(_make_settings(tmp_path / "unset", host_projects_dir=None))
    with TestClient(app_unset) as client:
        ids = _login_and_seed_project(client)
        r = client.get(f"/api/v1/projects/{ids['project_id']}/coder/local-repos")
        assert r.status_code == 200
        assert r.json() == {"host_projects_configured": False, "repos": []}

    # ADE_HOST_PROJECTS_DIR="" se convierte a Path("."); verificar que cuente como no configurado
    app_empty = _make_app(_make_settings(tmp_path / "empty", host_projects_dir=Path("")))
    with TestClient(app_empty) as client:
        ids = _login_and_seed_project(client)
        r_empty = client.get(f"/api/v1/projects/{ids['project_id']}/coder/local-repos")
        assert r_empty.status_code == 200
        assert r_empty.json() == {"host_projects_configured": False, "repos": []}

    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app", "main")
    app = _make_app(_make_settings(tmp_path / "cfg", host_projects_dir=host_dir))
    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        repos_res = client.get(f"/api/v1/projects/{pid}/coder/local-repos")
        assert repos_res.status_code == 200
        data = repos_res.json()
        assert data["host_projects_configured"] is True
        assert len(data["repos"]) == 1
        repo = data["repos"][0]
        assert repo["rel_path"] == "mi-app"
        assert repo["default_base_branch"] == "main"
        assert repo["test_command"] == "pytest"
        assert repo["setup_command"] == "pip install -e ."
        assert repo["copy_untracked_globs"] == [".env", ".env.local"]
        assert repo["auto_bootstrap"] is True

        bad_cfg = client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={"repo_rel_path": "../../etc", "default_base_branch": "main"},
        )
        assert bad_cfg.status_code == 400

        upsert = client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={
                "repo_rel_path": "mi-app",
                "default_base_branch": "main",
                "test_command": "pytest -q",
                "setup_command": "echo bootstrap",
                "copy_untracked_globs": [".env.test"],
                "auto_bootstrap": False,
            },
        )
        assert upsert.status_code == 200
        assert upsert.json()["test_command"] == "pytest -q"
        assert upsert.json()["auto_bootstrap"] is False

        repos_after = client.get(f"/api/v1/projects/{pid}/coder/local-repos").json()
        assert repos_after["repos"][0]["test_command"] == "pytest -q"
        assert repos_after["repos"][0]["setup_command"] == "echo bootstrap"
        assert repos_after["repos"][0]["copy_untracked_globs"] == [".env.test"]
        assert repos_after["repos"][0]["auto_bootstrap"] is False


def test_coder_api_rejects_non_cli_agent_and_path_traversal(tmp_path: Path) -> None:
    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app", "main")
    app = _make_app(_make_settings(tmp_path, host_projects_dir=host_dir))

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        r1 = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Test",
                "prompt": "Hola",
                "repo_rel_path": "mi-app",
                "agent_id": ids["http_agent_id"],
            },
        )
        assert r1.status_code == 400
        assert "CLI" in r1.json()["detail"]

        r2 = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Test",
                "prompt": "Hola",
                "repo_rel_path": "../../etc",
                "agent_id": ids["cli_agent_id"],
            },
        )
        assert r2.status_code == 400

        r3 = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Test",
                "prompt": "Hola",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
                "branch_name": "main",
            },
        )
        assert r3.status_code == 400


async def test_coder_api_full_lifecycle_diff_stop_redirect_handoff_tests_and_discard(
    tmp_path: Path,
) -> None:
    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app", "main")
    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        # Disable auto_bootstrap to avoid running pip install in offline test sandbox
        client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={
                "repo_rel_path": "mi-app",
                "default_base_branch": "main",
                "auto_bootstrap": False,
            },
        )

        created = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Fix OAuth",
                "prompt": "Corregir token UTC",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
                "model_id": "openai/gpt-5",
                "reasoning_effort": "high",
            },
        )
        assert created.status_code == 201
        task_data = created.json()
        task_id = task_data["id"]
        assert task_data["branch_name"] == "ade/fix-oauth"
        assert task_data["status"] == CodingTaskStatus.PREPARING.value
        assert task_data["reasoning_effort"] == "high"
        assert len(task_data["turns"]) == 1
        assert task_data["turns"][0]["kind"] == "initial"
        assert task_data["turns"][0]["status"] == "queued"

        # Verify job enqueued
        async with app.state.session_factory() as session:
            jobs = (
                await session.execute(
                    select(JobQueueItem).where(JobQueueItem.job_type == "prepare_coding_task")
                )
            ).scalars().all()
            assert len(jobs) == 1
            assert jobs[0].payload_json == {"task_id": task_id}

            await execute_prepare_coding_task(
                session,
                task_id=task_id,
                settings=settings,
                realtime_bus=app.state.realtime_bus,
            )

        # Modify a file inside the task sandbox to inspect diff
        detail = client.get(f"/api/v1/projects/{pid}/coder/tasks/{task_id}")
        assert detail.status_code == 200
        sandbox_path = Path(detail.json()["sandbox_path"])
        assert sandbox_path.exists()
        (sandbox_path / "oauth_fix.py").write_text("TOKEN_TZ = 'UTC'\n", encoding="utf-8")

        diff_res = client.get(f"/api/v1/projects/{pid}/coder/tasks/{task_id}/diff")
        assert diff_res.status_code == 200
        diff_json = diff_res.json()
        assert diff_json["has_changes"] is True
        assert "oauth_fix.py" in diff_json["files_changed"]
        assert diff_json["branch_name"] == "ade/fix-oauth"
        assert diff_json["base_branch"] == "main"

        listed = client.get(f"/api/v1/projects/{pid}/coder/tasks").json()
        assert len(listed) == 1
        assert client.get(f"/api/v1/projects/{pid}/coder/tasks?repo_rel_path=other").json() == []

        # Stop preserves sandbox & sets ready_for_review
        stop_res = client.post(f"/api/v1/projects/{pid}/coder/tasks/{task_id}/stop")
        assert stop_res.status_code == 200
        assert stop_res.json()["status"] == CodingTaskStatus.READY_FOR_REVIEW.value
        assert sandbox_path.exists()

        # Redirect creates turn 2
        redir_res = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/redirect",
            json={
                "instruction": "Agregá tests unitarios para UTC",
                "model_id": "openai/gpt-5-codex",
                "reasoning_effort": "medium",
            },
        )
        assert redir_res.status_code == 200
        assert redir_res.json()["status"] == CodingTaskStatus.QUEUED.value
        assert len(redir_res.json()["turns"]) == 2
        assert redir_res.json()["turns"][1]["kind"] == "redirect"
        assert redir_res.json()["turns"][1]["model_id"] == "openai/gpt-5-codex"

        # Handoff rejects non-CLI target agent
        bad_handoff = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/handoff",
            json={
                "target_agent_id": ids["http_agent_id"],
                "instruction": "Revisá esto",
            },
        )
        assert bad_handoff.status_code == 400
        assert "CLI" in bad_handoff.json()["detail"]

        # Handoff to QA CLI agent succeeds and moves to in_qa
        handoff_res = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/handoff",
            json={
                "target_agent_id": ids["qa_cli_agent_id"],
                "instruction": "Revisá y corré la suite de tests",
            },
        )
        assert handoff_res.status_code == 200
        assert handoff_res.json()["status"] == CodingTaskStatus.IN_QA.value
        assert len(handoff_res.json()["turns"]) == 3
        assert handoff_res.json()["turns"][2]["kind"] == "handoff"

        # Run tests in sandbox and persist default command
        test_res = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/run-tests",
            json={
                "command": 'python -c "print(\'tests ok\')"',
                "save_as_repo_default": True,
            },
        )
        assert test_res.status_code == 200
        assert test_res.json()["last_test_status"] == CodingTestStatus.PASSED.value
        assert "tests ok" in (test_res.json()["last_test_output"] or "")

        # Discard deletes sandbox and hides from default list
        del_res = client.delete(f"/api/v1/projects/{pid}/coder/tasks/{task_id}")
        assert del_res.status_code == 200
        assert del_res.json() == {"discarded": True}
        assert not sandbox_path.exists()
        assert client.get(f"/api/v1/projects/{pid}/coder/tasks").json() == []
        with_disc = client.get(
            f"/api/v1/projects/{pid}/coder/tasks?include_discarded=true"
        ).json()
        assert len(with_disc) == 1
        assert with_disc[0]["status"] == CodingTaskStatus.DISCARDED.value


async def test_coder_api_publish_branch_collision_and_post_publish_iterability(
    tmp_path: Path,
) -> None:
    host_dir = tmp_path / "host_projects"
    local_repo = _init_git_repo(host_dir / "mi-app", "main")
    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={
                "repo_rel_path": "mi-app",
                "default_base_branch": "main",
                "auto_bootstrap": False,
            },
        )

        created = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Feature Export",
                "prompt": "Agregar exportador CSV",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
            },
        ).json()
        task_id = created["id"]

        async with app.state.session_factory() as session:
            await execute_prepare_coding_task(
                session,
                task_id=task_id,
                settings=settings,
                realtime_bus=app.state.realtime_bus,
            )
            task = await session.get(CodingTask, task_id)
            assert task is not None
            task.status = CodingTaskStatus.READY_FOR_REVIEW.value
            await session.commit()
            sandbox_path = Path(task.sandbox_path)

        (sandbox_path / "export.py").write_text(
            "def export():\n    return 'csv'\n", encoding="utf-8"
        )

        # Create a divergent branch in local_repo with the same name to force 409 collision
        subprocess.run(
            ["git", "branch", "ade/feature-export"],
            cwd=local_repo,
            check=True,
            capture_output=True,
        )
        # Add an extra commit on local ade/feature-export so it's divergent from sandbox
        subprocess.run(
            ["git", "checkout", "ade/feature-export"],
            cwd=local_repo,
            check=True,
            capture_output=True,
        )
        (local_repo / "other.txt").write_text("divergent\n", encoding="utf-8")
        subprocess.run(["git", "add", "other.txt"], cwd=local_repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "Divergent"],
            cwd=local_repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "checkout", "main"], cwd=local_repo, check=True, capture_output=True)

        # First publish hits 409 collision with suggested_branch_name
        coll = client.post(f"/api/v1/projects/{pid}/coder/tasks/{task_id}/publish-branch")
        assert coll.status_code == 409
        coll_json = coll.json()
        assert coll_json["status"] == "collision"
        assert coll_json["suggested_branch_name"] == "ade/feature-export-v2"
        assert "detail" in coll_json

        # Publish with suggested branch name succeeds (200)
        pub = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/publish-branch",
            json={"branch_name": coll_json["suggested_branch_name"]},
        )
        assert pub.status_code == 200
        pub_json = pub.json()
        assert pub_json["status"] == "published"
        assert pub_json["branch_name"] == "ade/feature-export-v2"

        detail_after_pub = client.get(f"/api/v1/projects/{pid}/coder/tasks/{task_id}").json()
        assert detail_after_pub["status"] == CodingTaskStatus.BRANCH_PUBLISHED.value
        assert detail_after_pub["published_branch_name"] == "ade/feature-export-v2"

        # Spec §5.2: Post-publish iterability via redirect and handoff
        redir_after = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/redirect",
            json={"instruction": "Ajustar formato de fechas en CSV"},
        )
        assert redir_after.status_code == 200
        assert redir_after.json()["status"] == CodingTaskStatus.QUEUED.value

        handoff_after = client.post(
            f"/api/v1/projects/{pid}/coder/tasks/{task_id}/handoff",
            json={
                "target_agent_id": ids["qa_cli_agent_id"],
                "instruction": "Validar nuevo ajuste post-publicación",
            },
        )
        assert handoff_after.status_code == 200
        assert handoff_after.json()["status"] == CodingTaskStatus.IN_QA.value


async def test_coder_sse_forwarding_emits_coder_events(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, host_projects_dir=None)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]
        bus = app.state.realtime_bus

        async def _emit_later() -> None:
            for _ in range(100):
                if bus._local_subscribers.get("ade_events"):
                    break
                await asyncio.sleep(0.02)
            await bus.notify(
                "ade_events",
                {
                    "event_type": "coder_task_step",
                    "project_id": pid,
                    "task_id": "t1",
                    "step": {"kind": "read", "label": "Leyendo app.py", "status": "completed"},
                },
            )
            await bus.notify(
                "ade_events",
                {
                    "event_type": "coder_task_delta",
                    "project_id": pid,
                    "task_id": "t1",
                    "delta": "Analizando...",
                },
            )
            await bus.notify(
                "ade_events",
                {
                    "event_type": "coder_task_updated",
                    "project_id": pid,
                    "task_id": "t1",
                    "status": "ready_for_review",
                },
            )
            await bus.notify(
                "ade_events",
                {
                    "event_type": "coder_task_test_completed",
                    "project_id": pid,
                    "task_id": "t1",
                    "last_test_status": "passed",
                },
            )

        received_events: list[tuple[str, dict[str, Any]]] = []

        def _read_stream() -> None:
            with client.stream("GET", f"/api/v1/projects/{pid}/events/stream") as resp:
                assert resp.status_code == 200
                cur_event = ""
                for line in resp.iter_lines():
                    if line.startswith("event: "):
                        cur_event = line.removeprefix("event: ").strip()
                    elif line.startswith("data: "):
                        payload = json.loads(line.removeprefix("data: ").strip())
                        received_events.append((cur_event, payload))
                        if len(received_events) >= 4:
                            break

        reader_task = asyncio.create_task(asyncio.to_thread(_read_stream))
        emitter_task = asyncio.create_task(_emit_later())
        await asyncio.wait_for(asyncio.gather(reader_task, emitter_task), timeout=5.0)

        event_names = [ev for ev, _ in received_events]
        assert event_names == [
            "coder_task_step",
            "coder_task_delta",
            "coder_task_updated",
            "coder_task_test_completed",
        ]


async def test_coder_api_discard_active_task_handles_sandbox_permission_error(
    tmp_path: Path, monkeypatch: Any
) -> None:
    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app", "main")
    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={
                "repo_rel_path": "mi-app",
                "default_base_branch": "main",
                "auto_bootstrap": False,
            },
        )
        created = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Active Locked Task",
                "prompt": "Correr cambios",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
            },
        ).json()
        task_id = created["id"]

        async with app.state.session_factory() as session:
            run = AgentRun(
                project_id=pid,
                agent_id=ids["cli_agent_id"],
                conversation_id=None,
                status=RunStatus.RUNNING.value,
                trigger_type=RunTriggerType.MANUAL_TASK.value,
                input_json={"coding_task_id": task_id},
            )
            session.add(run)
            await session.flush()
            task = await session.get(CodingTask, task_id)
            assert task is not None
            task.status = CodingTaskStatus.RUNNING.value
            task.active_run_id = run.id
            await session.commit()
            run_id = run.id

        async def _locked_discard(_sandbox_path: Path) -> None:
            raise PermissionError("WinError 32: el proceso tiene un archivo bloqueado")

        monkeypatch.setattr("app.api.coder.discard_task_sandbox", _locked_discard)

        del_res = client.delete(f"/api/v1/projects/{pid}/coder/tasks/{task_id}")
        assert del_res.status_code == 200
        assert del_res.json() == {"discarded": True}

        async with app.state.session_factory() as session:
            refreshed_task = await session.get(CodingTask, task_id)
            refreshed_run = await session.get(AgentRun, run_id)
            turns = (
                (
                    await session.execute(
                        select(CodingTaskTurn).where(CodingTaskTurn.task_id == task_id)
                    )
                )
                .scalars()
                .all()
            )
            assert refreshed_task is not None
            assert refreshed_task.status == CodingTaskStatus.DISCARDED.value
            assert refreshed_task.active_run_id is None
            assert refreshed_run is not None
            assert refreshed_run.cancel_requested_at is not None
            assert turns[0].status == "cancelled"


async def test_coder_api_rejects_invalid_base_branch_and_active_publish(tmp_path: Path) -> None:
    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app", "main")
    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        bad_repo_cfg = client.put(
            f"/api/v1/projects/{pid}/coder/repos/config",
            json={"repo_rel_path": "mi-app", "default_base_branch": "-bad-ref"},
        )
        assert bad_repo_cfg.status_code == 400

        bad_task = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Bad base branch",
                "prompt": "Algo",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
                "base_branch": "-bad-ref",
            },
        )
        assert bad_task.status_code == 400

        created = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Active Publish Guard",
                "prompt": "Cambios en progreso",
                "repo_rel_path": "mi-app",
                "agent_id": ids["cli_agent_id"],
            },
        ).json()
        task_id = created["id"]

        for active_status in (
            CodingTaskStatus.PREPARING.value,
            CodingTaskStatus.QUEUED.value,
            CodingTaskStatus.RUNNING.value,
            CodingTaskStatus.IN_QA.value,
        ):
            async with app.state.session_factory() as session:
                task = await session.get(CodingTask, task_id)
                assert task is not None
                task.status = active_status
                await session.commit()

            pub_res = client.post(f"/api/v1/projects/{pid}/coder/tasks/{task_id}/publish-branch")
            assert pub_res.status_code == 409, (
                f"Esperado 409 para {active_status}, got {pub_res.status_code}"
            )
            assert "Detené" in pub_res.json()["detail"]


async def test_coder_api_allows_shared_cli_provider_from_another_owned_project(
    tmp_path: Path,
) -> None:
    host_dir = tmp_path / "host_projects"
    _init_git_repo(host_dir / "mi-app")
    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        # Crear un segundo proyecto del mismo owner con un agente que reutiliza el CLI provider
        proj_b = client.post(
            "/api/v1/projects",
            json={"name": "Proyecto Secundario", "description": "Comparte proveedor CLI"},
        )
        assert proj_b.status_code == 201
        pid_b = proj_b.json()["id"]

        agent_b = client.post(
            f"/api/v1/projects/{pid_b}/agents",
            json={
                "slug": "frontend",
                "name": "Frontend",
                "provider_connection_id": ids["cli_provider_id"],
                "model_id": "deepseek-v4.1-flash",
            },
        )
        assert agent_b.status_code == 201
        agent_b_id = agent_b.json()["id"]

        created = client.post(
            f"/api/v1/projects/{pid_b}/coder/tasks",
            json={
                "title": "Usar proveedor compartido",
                "prompt": "Revisar pantalla",
                "repo_rel_path": "mi-app",
                "agent_id": agent_b_id,
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["provider_connection_id"] == ids["cli_provider_id"]


async def test_coder_api_local_git_overview_checkout_merge_and_delete(tmp_path: Path) -> None:
    host_dir = tmp_path / "host_projects"
    repo_dir = _init_git_repo(host_dir / "mi-app")
    # Crear una rama ade/demo con un commit adicional
    subprocess.run(["git", "checkout", "-b", "ade/demo"], cwd=repo_dir, check=True)
    (repo_dir / "feature.txt").write_text("hola mundo\n", encoding="utf-8")
    subprocess.run(["git", "add", "feature.txt"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "feat: agregar feature"], cwd=repo_dir, check=True)
    subprocess.run(["git", "checkout", "main"], cwd=repo_dir, check=True)

    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]

        ov = client.get(
            f"/api/v1/projects/{pid}/coder/repos/git-overview",
            params={"repo_rel_path": "mi-app"},
        )
        assert ov.status_code == 200, ov.text
        ov_data = ov.json()
        assert ov_data["current_branch"] == "main"
        assert ov_data["is_clean"] is True
        branch_names = [b["name"] for b in ov_data["branches"]]
        assert "main" in branch_names and "ade/demo" in branch_names
        assert len(ov_data["recent_commits"]) >= 1

        # Bloquear borrado de main
        del_main = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/delete-branch",
            json={"repo_rel_path": "mi-app", "branch_name": "main"},
        )
        assert del_main.status_code == 400

        # Checkout ade/demo
        co = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/checkout",
            json={"repo_rel_path": "mi-app", "branch_name": "ade/demo"},
        )
        assert co.status_code == 200, co.text
        assert co.json()["overview"]["current_branch"] == "ade/demo"

        # Volver a main y mergear ade/demo explícitamente
        co_main = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/checkout",
            json={"repo_rel_path": "mi-app", "branch_name": "main"},
        )
        assert co_main.status_code == 200

        merged = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/merge",
            json={"repo_rel_path": "mi-app", "source_branch": "ade/demo"},
        )
        assert merged.status_code == 200, merged.text
        assert (repo_dir / "feature.txt").exists()

        # Borrar ade/demo ya mergeada
        deleted = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/delete-branch",
            json={"repo_rel_path": "mi-app", "branch_name": "ade/demo"},
        )
        assert deleted.status_code == 200, deleted.text
        remaining = [b["name"] for b in deleted.json()["overview"]["branches"]]
        assert "ade/demo" not in remaining

        # Crear un cambio sin guardar y commitearlo desde el endpoint
        (repo_dir / "notas.txt").write_text("pendiente\n", encoding="utf-8")
        committed = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/commit",
            json={
                "repo_rel_path": "mi-app",
                "message": "chore: guardar notas locales",
                "stage_all": True,
            },
        )
        assert committed.status_code == 200, committed.text
        assert committed.json()["overview"]["is_clean"] is True
        assert committed.json()["overview"]["recent_commits"][0]["subject"] == (
            "chore: guardar notas locales"
        )

        # Push hacia un remoto bare local configurado como origin
        bare_remote = tmp_path / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare_remote)], check=True)
        subprocess.run(
            ["git", "remote", "add", "origin", str(bare_remote)], cwd=repo_dir, check=True
        )
        pushed = client.post(
            f"/api/v1/projects/{pid}/coder/repos/git/push",
            json={"repo_rel_path": "mi-app"},
        )
        assert pushed.status_code == 200, pushed.text
        assert pushed.json()["ok"] is True


async def test_coder_api_discovers_repo_test_presets_for_task(tmp_path: Path) -> None:
    host_dir = tmp_path / "host_projects"
    repo_dir = _init_git_repo(host_dir / "monorepo")
    (repo_dir / "backend" / "tests").mkdir(parents=True)
    (repo_dir / "backend" / "pyproject.toml").write_text("[project]\nname='b'\n", encoding="utf-8")
    (repo_dir / "backend" / "uv.lock").write_text("", encoding="utf-8")
    (repo_dir / "backend" / "tests" / "test_auth.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    (repo_dir / "frontend").mkdir(parents=True)
    (repo_dir / "frontend" / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    (repo_dir / "frontend" / "package.json").write_text(
        '{"name":"web","scripts":{"typecheck":"tsc --noEmit","test":"vitest run"}}',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "feat: estructura tests"], cwd=repo_dir, check=True)

    settings = _make_settings(tmp_path, host_projects_dir=host_dir)
    app = _make_app(settings)

    with TestClient(app) as client:
        ids = _login_and_seed_project(client)
        pid = ids["project_id"]
        created = client.post(
            f"/api/v1/projects/{pid}/coder/tasks",
            json={
                "title": "Probar presets",
                "prompt": "Revisar tests",
                "repo_rel_path": "monorepo",
                "agent_id": ids["cli_agent_id"],
            },
        )
        assert created.status_code == 201, created.text
        task_id = created.json()["id"]

        presets_res = client.get(f"/api/v1/projects/{pid}/coder/tasks/{task_id}/test-presets")
        assert presets_res.status_code == 200, presets_res.text
        cmds = [p["command"] for p in presets_res.json()]
        assert "cd backend && uv run pytest" in cmds
        assert "cd backend && uv run pytest tests/test_auth.py" in cmds
        assert "cd frontend && pnpm test" in cmds
        assert "cd frontend && pnpm typecheck" in cmds



