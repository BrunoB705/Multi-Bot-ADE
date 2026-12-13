"""modo_coder_tasks_y_repos

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c2d3e4f5a6b7"
down_revision: str | None = "b1c2d3e4f5a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "coder_repo_configs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("repo_rel_path", sa.String(length=512), nullable=False),
        sa.Column(
            "default_base_branch", sa.String(length=120), server_default="main", nullable=False
        ),
        sa.Column("test_command", sa.String(length=512), nullable=True),
        sa.Column("setup_command", sa.String(length=512), nullable=True),
        sa.Column(
            "copy_untracked_globs_json",
            sa.JSON(),
            server_default='[".env", ".env.local"]',
            nullable=False,
        ),
        sa.Column("auto_bootstrap", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "repo_rel_path", name="uq_coder_repo_project_path"),
    )
    op.create_index(
        "ix_coder_repo_configs_project_id", "coder_repo_configs", ["project_id"], unique=False
    )

    op.create_table(
        "coding_tasks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("initial_prompt", sa.Text(), nullable=False),
        sa.Column("repo_name", sa.String(length=160), nullable=False),
        sa.Column("repo_rel_path", sa.String(length=512), nullable=False),
        sa.Column("base_branch", sa.String(length=120), server_default="main", nullable=False),
        sa.Column("base_commit_sha", sa.String(length=64), nullable=True),
        sa.Column("branch_name", sa.String(length=160), nullable=False),
        sa.Column("sandbox_path", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="preparing", nullable=False),
        sa.Column("current_agent_id", sa.String(length=36), nullable=True),
        sa.Column("active_run_id", sa.String(length=36), nullable=True),
        sa.Column("provider_connection_id", sa.String(length=36), nullable=True),
        sa.Column("model_id", sa.String(length=160), nullable=True),
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("test_command", sa.String(length=512), nullable=True),
        sa.Column("last_test_status", sa.String(length=24), server_default="none", nullable=False),
        sa.Column("last_test_output", sa.Text(), nullable=True),
        sa.Column("last_test_duration_ms", sa.Integer(), nullable=True),
        sa.Column("diff_stat", sa.Text(), nullable=True),
        sa.Column("files_changed_json", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("published_branch_name", sa.String(length=160), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bootstrap_log", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["active_run_id"], ["agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["current_agent_id"], ["agent_profiles.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["provider_connection_id"], ["provider_connections.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_coding_tasks_project_id", "coding_tasks", ["project_id"], unique=False)
    op.create_index(
        "ix_coding_tasks_repo_rel_path", "coding_tasks", ["repo_rel_path"], unique=False
    )
    op.create_index("ix_coding_tasks_status", "coding_tasks", ["status"], unique=False)
    op.create_index(
        "ix_coding_tasks_current_agent_id", "coding_tasks", ["current_agent_id"], unique=False
    )

    op.create_table(
        "coding_task_turns",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("task_id", sa.String(length=36), nullable=False),
        sa.Column("turn_index", sa.Integer(), nullable=False),
        sa.Column("agent_id", sa.String(length=36), nullable=True),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("kind", sa.String(length=24), server_default="initial", nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("model_id", sa.String(length=160), nullable=True),
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("summary_text", sa.Text(), nullable=True),
        sa.Column("steps_json", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agent_profiles.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["task_id"], ["coding_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "turn_index", name="uq_coding_task_turn_index"),
    )
    op.create_index(
        "ix_coding_task_turns_task_id", "coding_task_turns", ["task_id"], unique=False
    )
    op.create_index(
        "ix_coding_task_turns_agent_id", "coding_task_turns", ["agent_id"], unique=False
    )
    op.create_index("ix_coding_task_turns_run_id", "coding_task_turns", ["run_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_coding_task_turns_run_id", table_name="coding_task_turns")
    op.drop_index("ix_coding_task_turns_agent_id", table_name="coding_task_turns")
    op.drop_index("ix_coding_task_turns_task_id", table_name="coding_task_turns")
    op.drop_table("coding_task_turns")

    op.drop_index("ix_coding_tasks_current_agent_id", table_name="coding_tasks")
    op.drop_index("ix_coding_tasks_status", table_name="coding_tasks")
    op.drop_index("ix_coding_tasks_repo_rel_path", table_name="coding_tasks")
    op.drop_index("ix_coding_tasks_project_id", table_name="coding_tasks")
    op.drop_table("coding_tasks")

    op.drop_index("ix_coder_repo_configs_project_id", table_name="coder_repo_configs")
    op.drop_table("coder_repo_configs")
