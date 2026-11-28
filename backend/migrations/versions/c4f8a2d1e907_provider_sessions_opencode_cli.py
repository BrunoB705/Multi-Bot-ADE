"""Agregar tabla provider_sessions para sesiones persistentes nativas (opencode_cli).

Revision ID: c4f8a2d1e907
Revises: b2e7c9a4d512
Create Date: 2026-11-27 20:42:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c4f8a2d1e907"
down_revision = "b2e7c9a4d512"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "provider_sessions" not in existing_tables:
        op.create_table(
            "provider_sessions",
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
                nullable=False,
            ),
            sa.Column(
                "agent_id",
                sa.String(length=36),
                sa.ForeignKey("agent_profiles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "provider_type",
                sa.String(length=64),
                nullable=False,
                server_default="opencode_cli",
            ),
            sa.Column("external_session_id", sa.String(length=200), nullable=True),
            sa.Column("through_sequence", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("model_id", sa.String(length=160), nullable=True),
            sa.Column("workspace_path", sa.String(length=512), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "conversation_id",
                "agent_id",
                "provider_type",
                name="uq_provider_session_conv_agent_provider",
            ),
        )
        op.create_index("ix_provider_sessions_project_id", "provider_sessions", ["project_id"])
        op.create_index(
            "ix_provider_sessions_conversation_id", "provider_sessions", ["conversation_id"]
        )
        op.create_index("ix_provider_sessions_agent_id", "provider_sessions", ["agent_id"])


def downgrade() -> None:
    op.drop_table("provider_sessions")
