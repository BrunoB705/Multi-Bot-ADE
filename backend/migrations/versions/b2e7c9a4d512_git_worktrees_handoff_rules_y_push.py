"""Agregar soporte de Git repos, agent_worktrees, handoff_rules y push_device_tokens.

Revision ID: b2e7c9a4d512
Revises: a9c4e2f8b103
Create Date: 2026-11-27 19:55:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b2e7c9a4d512"
down_revision = "a9c4e2f8b103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    project_cols = {c["name"] for c in inspector.get_columns("projects")}

    if "git_repo_url" not in project_cols:
        op.add_column("projects", sa.Column("git_repo_url", sa.String(length=512), nullable=True))
    if "git_default_branch" not in project_cols:
        op.add_column(
            "projects",
            sa.Column(
                "git_default_branch",
                sa.String(length=120),
                nullable=False,
                server_default="main",
            ),
        )
    if "git_local_path" not in project_cols:
        op.add_column(
            "projects", sa.Column("git_local_path", sa.String(length=512), nullable=True)
        )
    if "git_credential_id" not in project_cols:
        op.add_column(
            "projects", sa.Column("git_credential_id", sa.String(length=36), nullable=True)
        )

    if "agent_worktrees" not in existing_tables:
        op.create_table(
            "agent_worktrees",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "project_id",
                sa.String(length=36),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "agent_id",
                sa.String(length=36),
                sa.ForeignKey("agent_profiles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "conversation_id",
                sa.String(length=36),
                sa.ForeignKey("conversations.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "run_id",
                sa.String(length=36),
                sa.ForeignKey("agent_runs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("branch_name", sa.String(length=160), nullable=False),
            sa.Column("worktree_path", sa.String(length=512), nullable=False),
            sa.Column("base_branch", sa.String(length=120), nullable=False, server_default="main"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
            sa.Column("change_summary", sa.Text(), nullable=True),
            sa.Column("diff_stat", sa.Text(), nullable=True),
            sa.Column("files_changed_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_agent_worktrees_project_id", "agent_worktrees", ["project_id"])
        op.create_index("ix_agent_worktrees_agent_id", "agent_worktrees", ["agent_id"])
        op.create_index("ix_agent_worktrees_status", "agent_worktrees", ["status"])

    if "handoff_rules" not in existing_tables:
        op.create_table(
            "handoff_rules",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "project_id",
                sa.String(length=36),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "conversation_id",
                sa.String(length=36),
                sa.ForeignKey("conversations.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column(
                "source_agent_id",
                sa.String(length=36),
                sa.ForeignKey("agent_profiles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "target_agent_id",
                sa.String(length=36),
                sa.ForeignKey("agent_profiles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "condition_type", sa.String(length=32), nullable=False, server_default="always"
            ),
            sa.Column("condition_value", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("prompt_template", sa.Text(), nullable=False, server_default=""),
            sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_handoff_rules_project_id", "handoff_rules", ["project_id"])
        op.create_index("ix_handoff_rules_conversation_id", "handoff_rules", ["conversation_id"])
        op.create_index("ix_handoff_rules_source_agent_id", "handoff_rules", ["source_agent_id"])
        op.create_index("ix_handoff_rules_is_enabled", "handoff_rules", ["is_enabled"])

    if "push_device_tokens" not in existing_tables:
        op.create_table(
            "push_device_tokens",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token", sa.String(length=256), nullable=False, unique=True),
            sa.Column("platform", sa.String(length=32), nullable=False, server_default="expo"),
            sa.Column("device_name", sa.String(length=160), nullable=False, server_default=""),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_push_device_tokens_user_id", "push_device_tokens", ["user_id"])


def downgrade() -> None:
    op.drop_table("push_device_tokens")
    op.drop_table("handoff_rules")
    op.drop_table("agent_worktrees")
    op.drop_column("projects", "git_credential_id")
    op.drop_column("projects", "git_local_path")
    op.drop_column("projects", "git_default_branch")
    op.drop_column("projects", "git_repo_url")
