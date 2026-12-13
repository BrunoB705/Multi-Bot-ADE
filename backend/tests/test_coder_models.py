from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.domain.enums import CodingTaskStatus, CodingTestStatus
from app.infrastructure.db.models import (
    AgentProfile,
    CoderRepoConfig,
    CodingTask,
    CodingTaskTurn,
    Project,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from tests.helpers import TEST_MASTER_KEY


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    db_file = tmp_path / "coder_models.db"
    return Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        **overrides,
    )


def test_coder_enums() -> None:
    assert [s.value for s in CodingTaskStatus] == [
        "preparing",
        "queued",
        "running",
        "ready_for_review",
        "in_qa",
        "branch_published",
        "failed",
        "discarded",
    ]
    assert [s.value for s in CodingTestStatus] == ["none", "running", "passed", "failed"]


def test_coder_settings_defaults_and_overrides(tmp_path: Path) -> None:
    default_settings = _make_settings(tmp_path)
    assert default_settings.host_projects_dir is None
    assert default_settings.coder_bootstrap_timeout_seconds == 300.0
    assert default_settings.coder_test_timeout_seconds == 180.0

    custom_dir = tmp_path / "repos"
    custom_settings = _make_settings(
        tmp_path,
        host_projects_dir=custom_dir,
        coder_bootstrap_timeout_seconds=120.0,
        coder_test_timeout_seconds=60.0,
    )
    assert custom_settings.host_projects_dir == custom_dir
    assert custom_settings.coder_bootstrap_timeout_seconds == 120.0
    assert custom_settings.coder_test_timeout_seconds == 60.0


@pytest.mark.asyncio
async def test_coder_models_roundtrip(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    session_factory = create_session_factory(engine)

    try:
        async with session_factory() as db_session:
            user = User(
                email="coder-owner@local.ade",
                display_name="Owner",
                password_hash="hashed",
            )
            db_session.add(user)
            await db_session.flush()

            project = Project(owner_user_id=user.id, name="Coder Project")
            db_session.add(project)
            await db_session.flush()

            agent = AgentProfile(
                project_id=project.id,
                slug="coder",
                name="Coder",
                model_id="openai/gpt-5",
            )
            db_session.add(agent)
            await db_session.flush()

            cfg = CoderRepoConfig(
                project_id=project.id,
                repo_rel_path="mi-app",
                default_base_branch="main",
                test_command="pytest",
                setup_command="uv sync",
                copy_untracked_globs_json=[".env", ".env.local"],
            )
            db_session.add(cfg)

            task = CodingTask(
                project_id=project.id,
                title="Fix login OAuth",
                initial_prompt="Corregir expiración UTC",
                repo_name="mi-app",
                repo_rel_path="mi-app",
                base_branch="main",
                branch_name="ade/fix-login-oauth",
                sandbox_path="sandbox_workspace/coder_tasks/t1",
                status=CodingTaskStatus.PREPARING.value,
                current_agent_id=agent.id,
                reasoning_effort="medium",
                last_test_status=CodingTestStatus.NONE.value,
            )
            db_session.add(task)
            await db_session.flush()

            turn = CodingTaskTurn(
                task_id=task.id,
                turn_index=1,
                agent_id=agent.id,
                prompt="Corregir expiración UTC",
                model_id="openai/gpt-5",
                reasoning_effort="medium",
                status="queued",
            )
            db_session.add(turn)
            await db_session.commit()

            loaded_cfg = (
                await db_session.execute(
                    select(CoderRepoConfig).where(CoderRepoConfig.id == cfg.id)
                )
            ).scalar_one()
            assert loaded_cfg.auto_bootstrap is True
            assert loaded_cfg.copy_untracked_globs_json == [".env", ".env.local"]

            loaded_task = (
                await db_session.execute(select(CodingTask).where(CodingTask.id == task.id))
            ).scalar_one()
            assert loaded_task.status == "preparing"
            assert loaded_task.branch_name == "ade/fix-login-oauth"
            assert loaded_task.last_test_status == "none"
            assert loaded_task.files_changed_json == []

            loaded_turn = (
                await db_session.execute(
                    select(CodingTaskTurn).where(CodingTaskTurn.id == turn.id)
                )
            ).scalar_one()
            assert loaded_turn.kind == "initial"
            assert loaded_turn.steps_json == []

            task_id = task.id
            agent_id = agent.id
            project_id = project.id

            # Verifica unicidad de (project_id, repo_rel_path)
            dup_cfg = CoderRepoConfig(
                project_id=project_id,
                repo_rel_path="mi-app",
            )
            db_session.add(dup_cfg)
            with pytest.raises(IntegrityError):
                await db_session.commit()
            await db_session.rollback()

            # Verifica unicidad de (task_id, turn_index)
            dup_turn = CodingTaskTurn(
                task_id=task_id,
                turn_index=1,
                agent_id=agent_id,
                prompt="Turno duplicado",
            )
            db_session.add(dup_turn)
            with pytest.raises(IntegrityError):
                await db_session.commit()
            await db_session.rollback()
    finally:
        await engine.dispose()
