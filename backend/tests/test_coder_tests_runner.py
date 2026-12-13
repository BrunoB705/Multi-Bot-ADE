from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.domain.enums import CodingTaskStatus, CodingTestStatus
from app.infrastructure.db.models import (
    AgentProfile,
    CoderRepoConfig,
    CodingTask,
    Project,
    ProviderConnection,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.realtime.bus import RealtimeBus
from app.runtime.coder_runtime import run_coding_task_tests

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


async def _setup_db(tmp_path: Path, *, timeout_seconds: float = 30.0):
    db_file = tmp_path / "coder_tests_runner.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox_root",
        coder_test_timeout_seconds=timeout_seconds,
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    session_factory = create_session_factory(engine)
    fake_bus = FakeRealtimeBus()
    return settings, engine, session_factory, fake_bus


async def _seed_task(
    session: Any,
    *,
    sandbox_dir: Path,
    create_sandbox: bool = True,
    test_command: str | None = None,
    status: str = CodingTaskStatus.READY_FOR_REVIEW.value,
) -> tuple[Project, CodingTask]:
    if create_sandbox:
        sandbox_dir.mkdir(parents=True, exist_ok=True)

    user = User(
        email="owner@local.ade",
        password_hash="not-used",
        display_name="Owner",
        is_owner=True,
    )
    session.add(user)
    await session.flush()

    project = Project(name="Proyecto Tests", owner_user_id=user.id)
    session.add(project)
    await session.flush()

    provider = ProviderConnection(
        project_id=project.id,
        name="CLI Provider",
        provider_type="opencode_cli",
        base_url="",
        is_enabled=True,
    )
    session.add(provider)
    await session.flush()

    coder = AgentProfile(
        project_id=project.id,
        slug="coder",
        name="Coder",
        system_instructions="Sos un ingeniero backend.",
        provider_connection_id=provider.id,
        model_id="openai/gpt-5",
    )
    session.add(coder)
    await session.flush()

    task = CodingTask(
        project_id=project.id,
        title="Ejecutar tests",
        initial_prompt="Correr tests del sandbox",
        repo_name="demo-app",
        repo_rel_path="demo-app",
        base_branch="main",
        branch_name="ade/ejecutar-tests",
        sandbox_path=str(sandbox_dir) if create_sandbox or sandbox_dir.name else "",
        status=status,
        current_agent_id=coder.id,
        provider_connection_id=provider.id,
        model_id="openai/gpt-5",
        test_command=test_command,
    )
    session.add(task)
    await session.commit()
    return project, task


@pytest.mark.asyncio
async def test_run_coding_task_tests_captures_pass_and_fail(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-pass-fail"
            project, task = await _seed_task(session, sandbox_dir=sandbox_dir)

            pass_cmd = f'"{sys.executable}" -c "print(\'12 passed\')"'
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=pass_cmd,
                save_as_repo_default=True,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert updated.last_test_status == CodingTestStatus.PASSED.value
            assert "12 passed" in (updated.last_test_output or "")
            assert updated.last_test_duration_ms is not None
            assert updated.last_test_duration_ms >= 0
            assert updated.test_command == pass_cmd

            repo_cfg = (
                await session.execute(
                    select(CoderRepoConfig).where(
                        CoderRepoConfig.project_id == project.id,
                        CoderRepoConfig.repo_rel_path == task.repo_rel_path,
                    )
                )
            ).scalar_one()
            assert repo_cfg.test_command == pass_cmd

            fail_cmd = (
                f'"{sys.executable}" -c "import sys; print(\'AssertionError\'); sys.exit(1)"'
            )
            failed = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=fail_cmd,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert failed.last_test_status == CodingTestStatus.FAILED.value
            assert "AssertionError" in (failed.last_test_output or "")
            assert failed.test_command == fail_cmd

            await session.refresh(repo_cfg)
            assert repo_cfg.test_command == pass_cmd

            completed_events = [
                ev for ev in fake_bus.events if ev.get("event_type") == "coder_task_test_completed"
            ]
            assert len(completed_events) == 2
            assert completed_events[0]["task_id"] == task.id
            assert completed_events[0]["last_test_status"] == CodingTestStatus.PASSED.value
            assert completed_events[1]["last_test_status"] == CodingTestStatus.FAILED.value
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_runs_strictly_inside_sandbox_and_updates_existing_repo_cfg(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-cwd"
            project, task = await _seed_task(session, sandbox_dir=sandbox_dir)
            existing_cfg = CoderRepoConfig(
                project_id=project.id,
                repo_rel_path="demo-app",
                default_base_branch="main",
                test_command="old-test-cmd",
            )
            session.add(existing_cfg)
            await session.commit()

            cmd = f'"{sys.executable}" -c "import os; print(os.getcwd())"'
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=cmd,
                save_as_repo_default=True,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert updated.last_test_status == CodingTestStatus.PASSED.value
            reported_cwd = Path((updated.last_test_output or "").strip()).resolve()
            assert reported_cwd == sandbox_dir.resolve()
            assert os.path.normcase(str(reported_cwd)) != os.path.normcase(os.getcwd())

            await session.refresh(existing_cfg)
            assert existing_cfg.test_command == cmd
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_command_fallback_hierarchy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-fallback"
            project, task = await _seed_task(
                session,
                sandbox_dir=sandbox_dir,
                test_command=f'"{sys.executable}" -c "print(\'from task\')"',
            )

            # 1) Fallback a task.test_command cuando command es None/vacío
            res1 = await run_coding_task_tests(
                session,
                task_id=task.id,
                command="   ",
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert res1.last_test_status == CodingTestStatus.PASSED.value
            assert "from task" in (res1.last_test_output or "")

            # 2) Fallback a CoderRepoConfig.test_command cuando task.test_command es None
            task.test_command = None
            session.add(
                CoderRepoConfig(
                    project_id=project.id,
                    repo_rel_path="demo-app",
                    test_command=f'"{sys.executable}" -c "print(\'from repo cfg\')"',
                )
            )
            await session.commit()

            res2 = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=None,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert res2.last_test_status == CodingTestStatus.PASSED.value
            assert "from repo cfg" in (res2.last_test_output or "")

            # 3) Fallback a detect_repo_commands sin command, task.test_command ni repo_cfg
            task.test_command = None
            cfg = (
                await session.execute(
                    select(CoderRepoConfig).where(CoderRepoConfig.project_id == project.id)
                )
            ).scalar_one()
            cfg.test_command = None
            await session.commit()

            detected_cmd = f'"{sys.executable}" -c "print(\'from detect\')"'
            monkeypatch.setattr(
                "app.runtime.coder_runtime.detect_repo_commands",
                lambda path: (None, detected_cmd) if path == sandbox_dir else (None, None),
            )
            res3 = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=None,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert res3.last_test_status == CodingTestStatus.PASSED.value
            assert "from detect" in (res3.last_test_output or "")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_redacts_secrets_and_truncates_to_24kb(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-redact"
            _, task = await _seed_task(session, sandbox_dir=sandbox_dir)

            cmd = (
                f'"{sys.executable}" -c "'
                "print('token=sk-supersecret1234567890'); "
                "print('gh=ghp_abcdef1234567890'); "
                "print('A' * 30000); "
                "print('FINAL_MARKER')"
                '"'
            )
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=cmd,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            output = updated.last_test_output or ""
            assert updated.last_test_status == CodingTestStatus.PASSED.value
            assert "sk-supersecret1234567890" not in output
            assert "ghp_abcdef1234567890" not in output
            assert "[REDACTED]" in output
            assert "FINAL_MARKER" in output
            assert len(output.encode("utf-8")) <= 24 * 1024
            assert len(output) <= 24_000
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_handles_timeout_with_partial_output(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(
        tmp_path, timeout_seconds=0.4
    )
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-timeout"
            _, task = await _seed_task(session, sandbox_dir=sandbox_dir)

            cmd = (
                f'"{sys.executable}" -c "'
                "import sys, time; "
                "print('running test 1', flush=True); "
                "time.sleep(5)"
                '"'
            )
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=cmd,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert updated.last_test_status == CodingTestStatus.FAILED.value
            assert updated.last_test_duration_ms is not None
            assert updated.last_test_duration_ms >= 300
            assert "timeout" in (updated.last_test_output or "").lower()
            assert "running test 1" in (updated.last_test_output or "")

            completed_events = [
                ev for ev in fake_bus.events if ev.get("event_type") == "coder_task_test_completed"
            ]
            assert len(completed_events) == 1
            assert completed_events[0]["last_test_status"] == CodingTestStatus.FAILED.value
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_validates_missing_task_sandbox_and_command(
    tmp_path: Path,
) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            with pytest.raises(ValueError, match="CodingTask"):
                await run_coding_task_tests(
                    session,
                    task_id="no-existe",
                    command="pytest",
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )

            missing_sandbox_dir = settings.sandbox_root / "coder_tasks" / "missing-dir"
            _, task_missing_sb = await _seed_task(
                session, sandbox_dir=missing_sandbox_dir, create_sandbox=False
            )
            with pytest.raises(ValueError, match="sandbox"):
                await run_coding_task_tests(
                    session,
                    task_id=task_missing_sb.id,
                    command="pytest",
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )

            empty_sb_task = CodingTask(
                project_id=task_missing_sb.project_id,
                title="Sin sandbox",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/sin-sandbox",
                sandbox_path="",
                status=CodingTaskStatus.READY_FOR_REVIEW.value,
            )
            session.add(empty_sb_task)
            await session.commit()
            with pytest.raises(ValueError, match="sandbox"):
                await run_coding_task_tests(
                    session,
                    task_id=empty_sb_task.id,
                    command="pytest",
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )

            no_cmd_dir = settings.sandbox_root / "coder_tasks" / "no-cmd"
            no_cmd_dir.mkdir(parents=True, exist_ok=True)
            no_cmd_task = CodingTask(
                project_id=task_missing_sb.project_id,
                title="Sin comando",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app-no-cfg",
                base_branch="main",
                branch_name="ade/sin-cmd",
                sandbox_path=str(no_cmd_dir),
                status=CodingTaskStatus.READY_FOR_REVIEW.value,
            )
            session.add(no_cmd_task)
            await session.commit()
            with pytest.raises(ValueError, match="comando"):
                await run_coding_task_tests(
                    session,
                    task_id=no_cmd_task.id,
                    command=None,
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )

            preparing_dir = settings.sandbox_root / "coder_tasks" / "preparing-task"
            preparing_dir.mkdir(parents=True, exist_ok=True)
            preparing_task = CodingTask(
                project_id=task_missing_sb.project_id,
                title="En preparación",
                initial_prompt="Algo",
                repo_name="demo-app",
                repo_rel_path="demo-app",
                base_branch="main",
                branch_name="ade/preparing",
                sandbox_path=str(preparing_dir),
                status=CodingTaskStatus.PREPARING.value,
                test_command="pytest",
            )
            session.add(preparing_task)
            await session.commit()
            with pytest.raises(ValueError, match="preparando"):
                await run_coding_task_tests(
                    session,
                    task_id=preparing_task.id,
                    command=None,
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_oserror_and_cancelled_do_not_leave_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import subprocess

    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-oserr"
            _, task = await _seed_task(session, sandbox_dir=sandbox_dir)

            def _raise_oserror(*_args: Any, **_kwargs: Any) -> Any:
                raise OSError("spawn failed: binary missing")

            monkeypatch.setattr(subprocess, "run", _raise_oserror)
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command="pytest",
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert updated.last_test_status == CodingTestStatus.FAILED.value
            assert "spawn failed" in (updated.last_test_output or "")
            assert any(
                ev.get("event_type") == "coder_task_test_completed"
                and ev.get("last_test_status") == CodingTestStatus.FAILED.value
                for ev in fake_bus.events
            )

            async def _raise_cancelled(*_args: Any, **_kwargs: Any) -> Any:
                raise asyncio.CancelledError

            monkeypatch.setattr(asyncio, "to_thread", _raise_cancelled)
            with pytest.raises(asyncio.CancelledError):
                await run_coding_task_tests(
                    session,
                    task_id=task.id,
                    command="pytest",
                    save_as_repo_default=False,
                    settings=settings,
                    realtime_bus=fake_bus,
                )
            await session.refresh(task)
            assert task.last_test_status == CodingTestStatus.FAILED.value
            assert "cancelada" in (task.last_test_output or "").lower()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_run_coding_task_tests_bounds_multibyte_output_preview(tmp_path: Path) -> None:
    settings, engine, session_factory, fake_bus = await _setup_db(tmp_path)
    try:
        async with session_factory() as session:
            sandbox_dir = settings.sandbox_root / "coder_tasks" / "t-utf8"
            _, task = await _seed_task(session, sandbox_dir=sandbox_dir)

            cmd = (
                f'"{sys.executable}" -c '
                '"import sys; sys.stdout.buffer.write((\'🔥\' * 800).encode(\'utf-8\'))"'
            )
            updated = await run_coding_task_tests(
                session,
                task_id=task.id,
                command=cmd,
                save_as_repo_default=False,
                settings=settings,
                realtime_bus=fake_bus,
            )
            assert updated.last_test_status == CodingTestStatus.PASSED.value
            completed_events = [
                ev for ev in fake_bus.events if ev.get("event_type") == "coder_task_test_completed"
            ]
            assert len(completed_events) == 1
            preview = completed_events[0]["output_preview"]
            assert isinstance(preview, str)
            assert len(preview.encode("utf-8")) <= 1500
    finally:
        await engine.dispose()

