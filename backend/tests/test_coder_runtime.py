from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import CodingTaskStatus, RunStatus
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    CoderRepoConfig,
    CodingTask,
    CodingTaskTurn,
    JobQueueItem,
    Project,
    ProviderConnection,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.llm.gemini_acp import AcpPermissionOption, AcpPermissionRequest
from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliCancelledError,
    OpenCodeCliError,
    OpenCodeCliResult,
    OpenCodeToolEvent,
)
from app.infrastructure.realtime.bus import RealtimeBus
from app.runtime.coder_runtime import (
    execute_coding_task_turn,
    execute_prepare_coding_task,
    format_human_tool_step,
    handoff_coding_task,
    redirect_coding_task,
    stop_coding_task,
)
from app.runtime.runner import AgentRuntime
from app.worker import _resolve_lane_key, run_worker_batch

TEST_MASTER_KEY = "o7G4c3m8r2Q5x9V1b6N0k3L7p4T8w2Z5j1H6d9F0a4E="


class FakeRealtimeBus(RealtimeBus):
    def __init__(self) -> None:
        super().__init__(database_url="")
        self.events: list[dict[str, Any]] = []

    async def notify_in_session(
        self,
        session: Any,
        channel: str,
        payload: dict[str, Any],
    ) -> None:
        self.events.append({"channel": channel, **payload})
        self._publish_local(channel, payload)

    async def notify(self, channel: str, payload: dict[str, Any]) -> None:
        self.events.append({"channel": channel, **payload})
        self._publish_local(channel, payload)


class FakeCliAdapter:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def run_turn(self, **kwargs: Any) -> OpenCodeCliResult:
        self.calls.append(kwargs)
        return await self._handler(kwargs)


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
    (repo_dir / "README.md").write_text("# Demo App\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Commit inicial"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    return repo_dir


async def _setup_env(tmp_path: Path):
    host_dir = tmp_path / "host_projects"
    repo_dir = _init_git_repo(host_dir / "demo-app", "main")
    db_file = tmp_path / "coder_runtime.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox_root",
        host_projects_dir=host_dir,
        coder_bootstrap_timeout_seconds=30.0,
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    session_factory = create_session_factory(engine)
    fake_bus = FakeRealtimeBus()
    return settings, engine, session_factory, fake_bus, repo_dir


async def _seed_base_entities(
    session: Any,
    *,
    provider_type: str = "opencode_cli",
) -> tuple[Project, ProviderConnection, AgentProfile, AgentProfile]:
    user = User(
        email="owner@local.ade",
        password_hash="not-used",
        display_name="Owner",
        is_owner=True,
    )
    session.add(user)
    await session.flush()

    project = Project(name="Proyecto Coder", owner_user_id=user.id)
    session.add(project)
    await session.flush()

    provider = ProviderConnection(
        project_id=project.id,
        name="CLI Provider",
        provider_type=provider_type,
        base_url="acp://cli" if "acp" in provider_type else "",
        is_enabled=True,
    )
    session.add(provider)
    await session.flush()

    coder = AgentProfile(
        project_id=project.id,
        slug="coder",
        name="Coder",
        system_instructions="Sos un ingeniero backend senior.",
        provider_connection_id=provider.id,
        model_id="openai/gpt-5",
    )
    qa = AgentProfile(
        project_id=project.id,
        slug="qa",
        name="QA Reviewer",
        system_instructions="Verificás calidad y casos borde.",
        provider_connection_id=provider.id,
        model_id="openai/gpt-5",
    )
    session.add_all([coder, qa])
    await session.flush()
    return project, provider, coder, qa


def test_format_human_tool_step_translates_common_tools() -> None:
    read_step = format_human_tool_step(
        "read", {"filePath": "backend/app/api/auth.py"}, "completed", 400
    )
    assert "auth.py" in read_step["label"]
    assert read_step["kind"] == "read"
    assert read_step["status"] == "completed"
    assert read_step["duration_ms"] == 400

    edit_step = format_human_tool_step(
        "Edit", {"file_path": "src/login.ts"}, "completed", 120
    )
    assert "login.ts" in edit_step["label"]
    assert edit_step["kind"] == "edit"

    cmd_step = format_human_tool_step(
        "bash", {"command": "pytest -q tests/test_auth.py"}, "failed", 850
    )
    assert "pytest" in cmd_step["label"]
    assert cmd_step["kind"] == "command"
    assert cmd_step["status"] == "failed"

    search_step = format_human_tool_step("grep", {"pattern": "verify_token"}, "ok", 50)
    assert "verify_token" in search_step["label"]
    assert search_step["kind"] == "search"


@pytest.mark.asyncio
async def test_prepare_coding_task_marks_failed_when_setup_command_fails(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            fail_cmd = (
                'python -c "import sys; sys.stderr.write(\'setup boom\'); sys.exit(1)"'
            )
            cfg = CoderRepoConfig(
                project_id=project.id,
                repo_rel_path="demo-app",
                default_base_branch="main",
                setup_command=fail_cmd,
                auto_bootstrap=True,
            )
            session.add(cfg)
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-fail"
            task = CodingTask(
                project_id=project.id,
                title="Fallar setup",
                initial_prompt="Hacer algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/fallar-setup",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id=coder.model_id,
            )
            session.add(task)
            await session.commit()

            result = await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            assert result.status == CodingTaskStatus.FAILED.value
            assert result.error_message
            assert result.bootstrap_log
            assert any(ev["event_type"] == "coder_task_updated" for ev in fake_bus.events)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_prepare_coding_task_success_copies_env_and_enqueues_turn_1(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus, repo_dir = await _setup_env(tmp_path)
    try:
        (repo_dir / ".env").write_text("SECRET_DEMO=1\n", encoding="utf-8")
        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            cfg = CoderRepoConfig(
                project_id=project.id,
                repo_rel_path="demo-app",
                default_base_branch="main",
                copy_untracked_globs_json=[".env"],
                auto_bootstrap=False,
            )
            session.add(cfg)
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-ok"
            task = CodingTask(
                project_id=project.id,
                title="Implementar feature",
                initial_prompt="Creá auth.py",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/implementar-feature",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id=coder.model_id,
            )
            session.add(task)
            await session.commit()

            result = await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            assert result.status == CodingTaskStatus.QUEUED.value
            assert result.base_commit_sha
            assert (sandbox_dir / ".env").read_text(encoding="utf-8") == "SECRET_DEMO=1\n"

            turns = (
                await session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.task_id == task.id)
                )
            ).scalars().all()
            assert len(turns) == 1
            assert turns[0].turn_index == 1
            assert turns[0].kind == "initial"

            jobs = (
                await session.execute(
                    select(JobQueueItem).where(JobQueueItem.job_type == "run_coding_task_turn")
                )
            ).scalars().all()
            assert len(jobs) == 1
            assert jobs[0].payload_json == {"task_id": task.id, "turn_id": turns[0].id}
            assert any(ev["event_type"] == "coder_task_step" for ev in fake_bus.events)
            assert any(ev["event_type"] == "coder_task_updated" for ev in fake_bus.events)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_execute_coding_task_turn_acp_permissions_live_steps_and_session_reuse(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, repo_dir = await _setup_env(tmp_path)
    outside_file = tmp_path / "outside_secret.txt"
    outside_file.write_text("no tocar", encoding="utf-8")
    try:
        perm_decisions: list[tuple[str, str]] = []

        async def _fake_acp_handler(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            cwd: Path = kwargs["cwd"]
            perm_handler = kwargs["permission_handler"]
            assert kwargs["reasoning_effort"] is None  # "default" normalizado a None

            inside_req = AcpPermissionRequest(
                tool_call_id="p1",
                title="Editar app.py",
                kind="edit",
                locations=[str(cwd / "app.py")],
                options=[
                    AcpPermissionOption("allow_1", "Allow", "allow_once"),
                    AcpPermissionOption("rej_1", "Reject", "reject_once"),
                ],
            )
            outside_req = AcpPermissionRequest(
                tool_call_id="p2",
                title="Editar fuera del sandbox",
                kind="edit",
                locations=[str(outside_file)],
                options=[
                    AcpPermissionOption("allow_2", "Allow", "allow_once"),
                    AcpPermissionOption("rej_2", "Reject", "reject_once"),
                ],
            )
            perm_decisions.append(("inside", await perm_handler(inside_req)))
            perm_decisions.append(("outside", await perm_handler(outside_req)))

            await kwargs["on_text_delta"]("Implementando cambio...")
            await kwargs["on_tool_event"](
                OpenCodeToolEvent(
                    tool_name="edit",
                    status="completed",
                    arguments={"filePath": "app.py"},
                    duration_ms=110,
                )
            )
            (cwd / "app.py").write_text("print('hola')\n", encoding="utf-8")
            return OpenCodeCliResult(
                content="Listo: agregué app.py",
                external_session_id="acp-sess-1",
                input_tokens=10,
                output_tokens=5,
                model_id=kwargs["model_id"],
            )

        fake_acp = FakeCliAdapter(_fake_acp_handler)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            gemini_acp_adapter=fake_acp,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(
                session, provider_type="gemini_acp"
            )
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-acp"
            task = CodingTask(
                project_id=project.id,
                title="Crear app.py",
                initial_prompt="Creá app.py",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/crear-app",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="gemini-2.5-pro",
                reasoning_effort="default",
            )
            session.add(task)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(
                        CodingTaskTurn.task_id == task.id, CodingTaskTurn.turn_index == 1
                    )
                )
            ).scalar_one()

            updated = await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )
            assert perm_decisions == [("inside", "allow"), ("outside", "reject")]
            assert updated.status == CodingTaskStatus.READY_FOR_REVIEW.value
            assert updated.active_run_id is None
            assert "app.py" in updated.files_changed_json
            assert updated.diff_stat
            assert any(ev["event_type"] == "coder_task_step" for ev in fake_bus.events)
            assert any(ev["event_type"] == "coder_task_delta" for ev in fake_bus.events)
            await session.refresh(turn1)
            assert turn1.status == "completed"
            assert len(turn1.steps_json) == 1
            assert "app.py" in turn1.steps_json[0]["label"]

            # Segundo turno con el mismo agente via redirect debe reutilizar external_session_id
            turn2 = await redirect_coding_task(
                session,
                task_id=task.id,
                instruction="Agregá docstring",
                model_id=None,
                reasoning_effort="default",
                provider_connection_id=None,
                realtime_bus=fake_bus,
            )
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn2.id, runtime=runtime
            )
            assert len(fake_acp.calls) == 2
            assert fake_acp.calls[0]["external_session_id"] is None
            assert fake_acp.calls[1]["external_session_id"] == "acp-sess-1"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_redirect_and_stop_cancel_active_run_preserve_sandbox_and_enqueue_new_turn(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-redir"
            sandbox_dir.mkdir(parents=True, exist_ok=True)
            partial_file = sandbox_dir / "wip.py"
            partial_file.write_text("# progreso previo\n", encoding="utf-8")

            running_task = CodingTask(
                project_id=project.id,
                title="Auth cookie",
                initial_prompt="Implementar auth",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/auth-cookie",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.RUNNING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(running_task)
            await session.flush()

            active_run = AgentRun(
                project_id=project.id,
                agent_id=coder.id,
                conversation_id=None,
                status=RunStatus.RUNNING.value,
            )
            session.add(active_run)
            await session.flush()

            running_task.active_run_id = active_run.id
            turn1 = CodingTaskTurn(
                task_id=running_task.id,
                turn_index=1,
                agent_id=coder.id,
                run_id=active_run.id,
                kind="initial",
                prompt="Implementar auth",
                status="running",
            )
            session.add(turn1)
            await session.commit()

            turn2 = await redirect_coding_task(
                session,
                task_id=running_task.id,
                instruction="Usá también fallback de cookie",
                model_id="openai/gpt-5",
                reasoning_effort="low",
                provider_connection_id=None,
                realtime_bus=fake_bus,
            )
            assert turn2.kind == "redirect"
            assert turn2.turn_index == 2
            assert turn2.reasoning_effort == "low"
            assert running_task.active_run_id is not None
            await session.refresh(active_run)
            assert active_run.cancel_requested_at is not None
            assert partial_file.read_text(encoding="utf-8") == "# progreso previo\n"

            # También probamos stop_coding_task preservando el sandbox
            active_run.cancel_requested_at = None
            await session.commit()
            stopped = await stop_coding_task(
                session, task_id=running_task.id, realtime_bus=fake_bus
            )
            await session.refresh(active_run)
            assert active_run.cancel_requested_at is not None
            assert partial_file.exists()
            assert stopped.sandbox_path == str(sandbox_dir)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_handoff_to_qa_sets_in_qa_and_keeps_same_sandbox_with_clean_session(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async def _fake_cli_handler(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            return OpenCodeCliResult(
                content="QA OK: todo verificado",
                external_session_id="ses-qa-1",
                model_id=kwargs["model_id"],
            )

        fake_cli = FakeCliAdapter(_fake_cli_handler)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, qa_agent = await _seed_base_entities(session)
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-qa"
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Expiración de token",
                initial_prompt="Manejar expiración",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/expiracion-token",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task)
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            (sandbox_dir / "auth.py").write_text("TOKEN_TTL = 60\n", encoding="utf-8")

            prev_run = AgentRun(
                project_id=project.id,
                agent_id=coder.id,
                conversation_id=None,
                status=RunStatus.COMPLETED.value,
                checkpoint_json={"external_session_id": "ses-coder-1"},
                result_text="Implementé TOKEN_TTL",
            )
            session.add(prev_run)
            await session.flush()

            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(
                        CodingTaskTurn.task_id == task.id, CodingTaskTurn.turn_index == 1
                    )
                )
            ).scalar_one()
            turn1.run_id = prev_run.id
            turn1.status = "completed"
            turn1.summary_text = "Implementé TOKEN_TTL"
            task.status = CodingTaskStatus.READY_FOR_REVIEW.value
            await session.commit()

            turn2 = await handoff_coding_task(
                session,
                task_id=task.id,
                target_agent_id=qa_agent.id,
                instruction="Verificá los casos borde de expiración",
                model_id=None,
                reasoning_effort="high",
                provider_connection_id=None,
                realtime_bus=fake_bus,
            )
            assert turn2.kind == "handoff"
            assert task.status == CodingTaskStatus.IN_QA.value
            assert task.current_agent_id == qa_agent.id

            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn2.id, runtime=runtime
            )
            assert len(fake_cli.calls) == 1
            assert fake_cli.calls[0]["external_session_id"] is None  # sesión limpia en posta
            assert "auth.py" in fake_cli.calls[0]["prompt"]
            assert task.status == CodingTaskStatus.READY_FOR_REVIEW.value
            assert task.sandbox_path == str(sandbox_dir)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_parallel_coding_tasks_run_concurrently_in_worker_lanes(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        barrier = asyncio.Barrier(2)

        async def _parallel_handler(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            await asyncio.wait_for(barrier.wait(), timeout=3.0)
            return OpenCodeCliResult(
                content="Hecho en paralelo",
                external_session_id=f"ses-{kwargs['cwd'].name}",
                model_id=kwargs["model_id"],
            )

        fake_cli = FakeCliAdapter(_parallel_handler)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            t1 = CodingTask(
                project_id=project.id,
                title="Tarea A",
                initial_prompt="Hacer A",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/tarea-a",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-a"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            t2 = CodingTask(
                project_id=project.id,
                title="Tarea B",
                initial_prompt="Hacer B",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/tarea-b",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-b"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add_all([t1, t2])
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=t1.id, settings=settings, realtime_bus=fake_bus
            )
            await execute_prepare_coding_task(
                session, task_id=t2.id, settings=settings, realtime_bus=fake_bus
            )

            jobs = (
                await session.execute(
                    select(JobQueueItem).where(JobQueueItem.job_type == "run_coding_task_turn")
                )
            ).scalars().all()
            assert len(jobs) == 2
            lane_a = await _resolve_lane_key(session_factory, jobs[0])
            lane_b = await _resolve_lane_key(session_factory, jobs[1])
            assert lane_a == f"coder_task:{jobs[0].payload_json['task_id']}"
            assert lane_b == f"coder_task:{jobs[1].payload_json['task_id']}"
            assert lane_a != lane_b

            # Si compartieran lane del mismo agente, el Barrier(2) haría deadlock.
            processed = await run_worker_batch(
                session_factory=session_factory,
                runtime=runtime,
                worker_id="w-parallel",
                max_concurrency=2,
            )
            assert processed == 2
            assert len(fake_cli.calls) == 2

            # Verificar que ambas terminaron en READY_FOR_REVIEW
            await session.refresh(t1)
            await session.refresh(t2)
            assert t1.status == CodingTaskStatus.READY_FOR_REVIEW.value
            assert t2.status == CodingTaskStatus.READY_FOR_REVIEW.value
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_execute_coding_task_turn_rejects_non_cli_provider_and_normalizes_default_effort(
    tmp_path: Path,
) -> None:
    from app.infrastructure.llm.opencode_cli import _normalize_reasoning_effort

    assert _normalize_reasoning_effort("default") is None
    assert _normalize_reasoning_effort("DEFAULT") is None
    assert _normalize_reasoning_effort("   ") is None
    assert _normalize_reasoning_effort("high") == "high"

    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async with session_factory() as session:
            project, _, coder, _ = await _seed_base_entities(
                session, provider_type="openai_compatible"
            )
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-noncli"
            sandbox_dir.mkdir(parents=True, exist_ok=True)
            task = CodingTask(
                project_id=project.id,
                title="Proveedor no CLI",
                initial_prompt="No debe correr",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/no-cli",
                sandbox_path=str(sandbox_dir),
                status=CodingTaskStatus.QUEUED.value,
                current_agent_id=coder.id,
                provider_connection_id=coder.provider_connection_id,
                model_id="gpt-4o",
            )
            session.add(task)
            await session.flush()
            turn = CodingTaskTurn(
                task_id=task.id,
                turn_index=1,
                agent_id=coder.id,
                kind="initial",
                prompt="No debe correr",
                status="queued",
            )
            session.add(turn)
            await session.commit()

            runtime = AgentRuntime(
                settings=settings,
                secret_vault=SecretVault(settings.master_key),
                realtime_bus=fake_bus,
            )
            res = await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn.id, runtime=runtime
            )
            assert res.status == CodingTaskStatus.FAILED.value
            assert "CLI/ACP" in (res.error_message or "")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stop_coding_task_cancels_queued_turn_so_it_does_not_execute(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async def _never_called(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            raise AssertionError("No debería ejecutarse un turno frenado en cola")

        fake_cli = FakeCliAdapter(_never_called)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Frenar en cola",
                initial_prompt="No debe arrancar",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/frenar-en-cola",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-stop-q"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task)
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.task_id == task.id)
                )
            ).scalar_one()
            assert turn1.status == "queued"

            stopped = await stop_coding_task(session, task_id=task.id, realtime_bus=fake_bus)
            assert stopped.status == CodingTaskStatus.READY_FOR_REVIEW.value
            await session.refresh(turn1)
            assert turn1.status == "cancelled"

            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )
            assert fake_cli.calls == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stale_cancelled_turn_after_handoff_does_not_overwrite_in_qa_status(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        task_ref: dict[str, str] = {}

        async def _handoff_mid_turn(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            if len(fake_cli.calls) == 1:
                # Simula posta concurrente mientras turn_1 sigue corriendo
                async with session_factory() as other_sess:
                    await handoff_coding_task(
                        other_sess,
                        task_id=task_ref["task_id"],
                        target_agent_id=task_ref["qa_id"],
                        instruction="Revisá en QA",
                        model_id=None,
                        reasoning_effort=None,
                        provider_connection_id=None,
                        realtime_bus=fake_bus,
                    )
                assert await kwargs["should_cancel"]() is True
                raise OpenCodeCliCancelledError("Cancelado por posta")
            return OpenCodeCliResult(
                content="QA aprobado",
                external_session_id="ses-qa-ok",
                model_id=kwargs["model_id"],
            )

        fake_cli = FakeCliAdapter(_handoff_mid_turn)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, qa_agent = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Posta en vivo",
                initial_prompt="Implementar feature",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/posta-en-vivo",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-stale"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task)
            await session.commit()

            task_ref["task_id"] = task.id
            task_ref["qa_id"] = qa_agent.id

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(
                        CodingTaskTurn.task_id == task.id, CodingTaskTurn.turn_index == 1
                    )
                )
            ).scalar_one()

            fake_bus.events.clear()
            after_turn1 = await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )
            await session.refresh(turn1)
            assert turn1.status == "cancelled"
            assert after_turn1.status == CodingTaskStatus.IN_QA.value
            assert after_turn1.active_run_id is None
            assert not any(
                ev.get("event_type") == "coder_task_updated"
                and ev.get("status") == CodingTaskStatus.READY_FOR_REVIEW.value
                for ev in fake_bus.events
            )

            turn2 = (
                await session.execute(
                    select(CodingTaskTurn).where(
                        CodingTaskTurn.task_id == task.id, CodingTaskTurn.turn_index == 2
                    )
                )
            ).scalar_one()
            after_turn2 = await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn2.id, runtime=runtime
            )
            assert after_turn2.status == CodingTaskStatus.READY_FOR_REVIEW.value
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cli_session_resume_failure_falls_back_to_full_task_and_sandbox_context(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async def _resume_fails_once(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            cwd: Path = kwargs["cwd"]
            if kwargs["external_session_id"] == "ses-expired":
                raise OpenCodeCliError("session expired")
            if len(fake_cli.calls) == 1:
                (cwd / "feature.py").write_text("x = 1\n", encoding="utf-8")
                return OpenCodeCliResult(
                    content="Creé feature.py",
                    external_session_id="ses-expired",
                    model_id=kwargs["model_id"],
                )
            return OpenCodeCliResult(
                content="Completado con contexto completo",
                external_session_id="ses-fresh",
                model_id=kwargs["model_id"],
            )

        fake_cli = FakeCliAdapter(_resume_fails_once)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Fallback de sesión",
                initial_prompt="Creá feature.py con constante x=1",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/fallback-sesion",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-fallback"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task)
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.task_id == task.id)
                )
            ).scalar_one()
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )

            turn2 = await redirect_coding_task(
                session,
                task_id=task.id,
                instruction="Sumá y=2 en feature.py",
                model_id=None,
                reasoning_effort=None,
                provider_connection_id=None,
                realtime_bus=fake_bus,
            )
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn2.id, runtime=runtime
            )

            # Call 0: turn 1, Call 1: turn 2 resume attempt (minimal), Call 2: turn 2 clean fallback
            assert len(fake_cli.calls) == 3
            assert fake_cli.calls[1]["external_session_id"] == "ses-expired"
            assert fake_cli.calls[2]["external_session_id"] is None
            fallback_prompt = fake_cli.calls[2]["prompt"]
            assert coder.system_instructions in fallback_prompt
            assert task.initial_prompt in fallback_prompt
            assert "feature.py" in fallback_prompt
            assert "Sumá y=2 en feature.py" in fallback_prompt
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_delta_coalesces_bursts_and_flushes_before_task_updated(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    settings.delta_flush_interval_ms = 250
    try:
        async def _burst_handler(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            on_delta = kwargs["on_text_delta"]
            for i in range(10):
                await on_delta(f"tok{i} ")
            return OpenCodeCliResult(
                content="tok0 tok1 tok2 tok3 tok4 tok5 tok6 tok7 tok8 tok9",
                external_session_id="ses-burst",
                model_id=kwargs["model_id"],
            )

        fake_cli = FakeCliAdapter(_burst_handler)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Coalesce deltas",
                initial_prompt="Emitir burst de tokens",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/coalesce-deltas",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-burst"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task)
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.task_id == task.id)
                )
            ).scalar_one()

            fake_bus.events.clear()
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )

            delta_indices = [
                idx
                for idx, ev in enumerate(fake_bus.events)
                if ev.get("event_type") == "coder_task_delta"
            ]
            final_updated_idx = max(
                idx
                for idx, ev in enumerate(fake_bus.events)
                if ev.get("event_type") == "coder_task_updated"
                and ev.get("status") == CodingTaskStatus.READY_FOR_REVIEW.value
            )
            assert 1 <= len(delta_indices) < 10
            assert max(delta_indices) < final_updated_idx
            combined_delta = "".join(fake_bus.events[i]["delta"] for i in delta_indices)
            assert combined_delta == "".join(f"tok{i} " for i in range(10))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_emit_task_updated_bounds_payload_and_bus_preserves_task_id_on_truncation(
    tmp_path: Path,
) -> None:
    import json
    from types import SimpleNamespace

    from app.runtime.coder_runtime import emit_coding_task_updated

    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            task = CodingTask(
                project_id=project.id,
                title="Payload grande",
                initial_prompt="Muchos cambios",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/payload-grande",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-big"),
                status=CodingTaskStatus.READY_FOR_REVIEW.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                diff_stat="D" * 5000,
                files_changed_json=[f"src/module_{i}/file_{i}.py" for i in range(80)],
                error_message="E" * 2000,
            )
            session.add(task)
            await session.commit()

            fake_bus.events.clear()
            await emit_coding_task_updated(session, fake_bus, task)
            assert len(fake_bus.events) == 1
            ev = fake_bus.events[0]
            assert len(ev["diff_stat"]) == 1000
            assert len(ev["files_changed"]) == 25
            assert ev["files_changed_count"] == 80
            assert len(ev["error_message"]) == 500

        # Verificar que bus.notify_in_session preserva task_id y status si PG excede 7000 bytes
        captured_raw: list[str] = []

        class _FakePgSession:
            def get_bind(self) -> Any:
                return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

            async def execute(self, _stmt: Any, params: dict[str, Any]) -> None:
                captured_raw.append(params["payload"])

        pg_bus = RealtimeBus(database_url="postgresql://user:pass@localhost/db")
        await pg_bus.notify_in_session(
            _FakePgSession(),  # type: ignore[arg-type]
            "ade_events",
            {
                "event_type": "coder_task_updated",
                "project_id": "proj-1",
                "task_id": "task-999",
                "status": "ready_for_review",
                "huge_field": "X" * 9000,
            },
        )
        assert len(captured_raw) == 1
        truncated = json.loads(captured_raw[0])
        assert truncated["truncated"] is True
        assert truncated["event_type"] == "coder_task_updated"
        assert truncated["project_id"] == "proj-1"
        assert truncated["task_id"] == "task-999"
        assert truncated["status"] == "ready_for_review"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_bootstrap_race_respects_discarded_and_stopped_and_preparing_is_guarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.infrastructure.git.coder_git import clone_and_bootstrap_sandbox as real_clone

    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async with session_factory() as session:
            project, provider, coder, qa = await _seed_base_entities(session)
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            sandbox_discard = settings.sandbox_root / "coder_tasks" / "t-disc-race"
            task_disc = CodingTask(
                project_id=project.id,
                title="Descartada en vuelo",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/descartada-vuelo",
                sandbox_path=str(sandbox_discard),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task_disc)
            await session.commit()

            # Mientras está PREPARING, redirect y handoff deben rechazarse
            with pytest.raises(ValueError, match="preparing"):
                await redirect_coding_task(
                    session,
                    task_id=task_disc.id,
                    instruction="Cambiar rumbo",
                    model_id=None,
                    reasoning_effort=None,
                    provider_connection_id=None,
                    realtime_bus=fake_bus,
                )
            with pytest.raises(ValueError, match="preparing"):
                await handoff_coding_task(
                    session,
                    task_id=task_disc.id,
                    target_agent_id=qa.id,
                    instruction="Revisar",
                    model_id=None,
                    reasoning_effort=None,
                    provider_connection_id=None,
                    realtime_bus=fake_bus,
                )

            # Simular discard en otra sesión mientras clone_and_bootstrap_sandbox se ejecuta
            async def _clone_then_discard(**kwargs: Any) -> Any:
                res = await real_clone(**kwargs)
                async with session_factory() as other_sess:
                    t_other = await other_sess.get(CodingTask, task_disc.id)
                    assert t_other is not None
                    t_other.status = CodingTaskStatus.DISCARDED.value
                    await other_sess.commit()
                return res

            monkeypatch.setattr(
                "app.runtime.coder_runtime.clone_and_bootstrap_sandbox", _clone_then_discard
            )
            res_disc = await execute_prepare_coding_task(
                session, task_id=task_disc.id, settings=settings, realtime_bus=fake_bus
            )
            assert res_disc.status == CodingTaskStatus.DISCARDED.value
            assert not sandbox_discard.exists()
            jobs_disc = (
                await session.execute(
                    select(JobQueueItem).where(JobQueueItem.job_type == "run_coding_task_turn")
                )
            ).scalars().all()
            assert jobs_disc == []

            # Simular stop (READY_FOR_REVIEW) en otra sesión durante clone_and_bootstrap_sandbox
            sandbox_stop = settings.sandbox_root / "coder_tasks" / "t-stop-race"
            task_stop = CodingTask(
                project_id=project.id,
                title="Detenida en vuelo",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/detenida-vuelo",
                sandbox_path=str(sandbox_stop),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task_stop)
            await session.commit()

            async def _clone_then_stop(**kwargs: Any) -> Any:
                res = await real_clone(**kwargs)
                async with session_factory() as other_sess:
                    t_other = await other_sess.get(CodingTask, task_stop.id)
                    assert t_other is not None
                    t_other.status = CodingTaskStatus.READY_FOR_REVIEW.value
                    await other_sess.commit()
                return res

            monkeypatch.setattr(
                "app.runtime.coder_runtime.clone_and_bootstrap_sandbox", _clone_then_stop
            )
            res_stop = await execute_prepare_coding_task(
                session, task_id=task_stop.id, settings=settings, realtime_bus=fake_bus
            )
            assert res_stop.status == CodingTaskStatus.READY_FOR_REVIEW.value
            assert res_stop.base_commit_sha is not None
            assert sandbox_stop.exists()
            jobs_stop = (
                await session.execute(
                    select(JobQueueItem).where(JobQueueItem.job_type == "run_coding_task_turn")
                )
            ).scalars().all()
            assert jobs_stop == []

            # Simular fallo de bootstrap luego de que la tarea fue descartada en otra sesión
            from app.infrastructure.git.coder_git import CoderGitError

            sandbox_err = settings.sandbox_root / "coder_tasks" / "t-disc-err-race"
            sandbox_err.mkdir(parents=True, exist_ok=True)
            task_err = CodingTask(
                project_id=project.id,
                title="Descartada antes de fallar bootstrap",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/descartada-err",
                sandbox_path=str(sandbox_err),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="openai/gpt-5",
            )
            session.add(task_err)
            await session.commit()

            async def _clone_discard_then_fail(**_kwargs: Any) -> Any:
                async with session_factory() as other_sess:
                    t_other = await other_sess.get(CodingTask, task_err.id)
                    assert t_other is not None
                    t_other.status = CodingTaskStatus.DISCARDED.value
                    await other_sess.commit()
                raise CoderGitError("bootstrap falló")

            monkeypatch.setattr(
                "app.runtime.coder_runtime.clone_and_bootstrap_sandbox", _clone_discard_then_fail
            )
            res_err = await execute_prepare_coding_task(
                session, task_id=task_err.id, settings=settings, realtime_bus=fake_bus
            )
            assert res_err.status == CodingTaskStatus.DISCARDED.value
            assert not sandbox_err.exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cli_session_reuse_survives_adapter_resolved_model_id(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus, _ = await _setup_env(tmp_path)
    try:
        async def _resolving_model_handler(kwargs: dict[str, Any]) -> OpenCodeCliResult:
            return OpenCodeCliResult(
                content="Hecho",
                external_session_id="ses-default-resolved",
                # El adaptador reporta el modelo concreto aunque el turno pidió "default"
                model_id="openai/gpt-5",
            )

        fake_cli = FakeCliAdapter(_resolving_model_handler)
        runtime = AgentRuntime(
            settings=settings,
            secret_vault=SecretVault(settings.master_key),
            realtime_bus=fake_bus,
            opencode_cli_adapter=fake_cli,
        )

        async with session_factory() as session:
            project, provider, coder, _ = await _seed_base_entities(session)
            coder.model_id = "default"
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    auto_bootstrap=False,
                )
            )
            task = CodingTask(
                project_id=project.id,
                title="Reusar sesion con default",
                initial_prompt="Creá helper.py",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/reusar-default",
                sandbox_path=str(settings.sandbox_root / "coder_tasks" / "t-default-reuse"),
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=coder.id,
                provider_connection_id=provider.id,
                model_id="default",
            )
            session.add(task)
            await session.commit()

            await execute_prepare_coding_task(
                session, task_id=task.id, settings=settings, realtime_bus=fake_bus
            )
            turn1 = (
                await session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.task_id == task.id)
                )
            ).scalar_one()
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn1.id, runtime=runtime
            )

            turn2 = await redirect_coding_task(
                session,
                task_id=task.id,
                instruction="Sumá un test rápido",
                model_id=None,
                reasoning_effort=None,
                provider_connection_id=None,
                realtime_bus=fake_bus,
            )
            await execute_coding_task_turn(
                session, task_id=task.id, turn_id=turn2.id, runtime=runtime
            )

            assert len(fake_cli.calls) == 2
            assert fake_cli.calls[0]["external_session_id"] is None
            assert fake_cli.calls[1]["external_session_id"] == "ses-default-resolved"
    finally:
        await engine.dispose()



