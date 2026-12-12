"""etapa3_channel_bridges_discord_telegram

Revision ID: b1c2d3e4f5a6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-12 20:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b1c2d3e4f5a6"
down_revision: str | None = "a9b8c7d6e5f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "channel_bridge_configs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("platform", sa.String(length=24), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("bot_token_credential_id", sa.String(length=36), nullable=True),
        sa.Column(
            "allowed_external_user_ids_json", sa.JSON(), server_default="[]", nullable=False
        ),
        sa.Column("default_project_id", sa.String(length=36), nullable=True),
        sa.Column("default_conversation_id", sa.String(length=36), nullable=True),
        sa.Column("notify_approvals", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["bot_token_credential_id"], ["secret_credentials.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["default_conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["default_project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("platform"),
    )

    op.create_table(
        "channel_bindings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("bridge_id", sa.String(length=36), nullable=False),
        sa.Column("platform", sa.String(length=24), nullable=False),
        sa.Column("external_chat_id", sa.String(length=120), nullable=False),
        sa.Column("external_label", sa.String(length=160), server_default="", nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["bridge_id"], ["channel_bridge_configs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("platform", "external_chat_id", name="uq_channel_binding_platform_chat"),
    )
    op.create_index(
        "ix_channel_bindings_bridge_id", "channel_bindings", ["bridge_id"], unique=False
    )
    op.create_index(
        "ix_channel_bindings_external_chat_id",
        "channel_bindings",
        ["external_chat_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_channel_bindings_external_chat_id", table_name="channel_bindings")
    op.drop_index("ix_channel_bindings_bridge_id", table_name="channel_bindings")
    op.drop_table("channel_bindings")
    op.drop_table("channel_bridge_configs")
