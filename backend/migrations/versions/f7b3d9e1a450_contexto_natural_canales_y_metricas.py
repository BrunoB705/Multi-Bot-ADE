"""contexto_natural_canales_y_metricas

Revision ID: f7b3d9e1a450
Revises: e4a8c1d9f320
Create Date: 2026-11-26 20:50:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7b3d9e1a450"
down_revision: str | None = "e4a8c1d9f320"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "conversations",
        sa.Column("chat_mode", sa.String(length=24), nullable=False, server_default="natural"),
    )
    op.add_column(
        "conversations",
        sa.Column("summary_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "summary_through_sequence",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    op.add_column(
        "messages",
        sa.Column("sequence", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "messages",
        sa.Column(
            "reply_to_message_id",
            sa.String(length=36),
            sa.ForeignKey("messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_messages_conversation_seq", "messages", ["conversation_id", "sequence"], unique=False
    )

    op.add_column(
        "agent_runs",
        sa.Column(
            "cached_input_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
    )
    op.add_column(
        "agent_runs",
        sa.Column("reasoning_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "agent_runs",
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
    )

    op.create_table(
        "conversation_memories",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(length=36),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("author_type", sa.String(length=16), nullable=False, server_default="agent"),
        sa.Column("author_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_conversation_memories_conversation_id",
        "conversation_memories",
        ["conversation_id"],
        unique=False,
    )

    op.create_table(
        "conversation_agent_cursors",
        sa.Column(
            "conversation_id",
            sa.String(length=36),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "agent_id",
            sa.String(length=36),
            sa.ForeignKey("agent_profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "delivered_through_sequence",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "delivered_summary_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "delivered_facts_hash", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "delivered_memories_hash", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("conversation_agent_cursors")
    op.drop_index(
        "ix_conversation_memories_conversation_id", table_name="conversation_memories"
    )
    op.drop_table("conversation_memories")
    op.drop_column("agent_runs", "ttft_ms")
    op.drop_column("agent_runs", "reasoning_tokens")
    op.drop_column("agent_runs", "cached_input_tokens")
    op.drop_index("ix_messages_conversation_seq", table_name="messages")
    op.drop_column("messages", "reply_to_message_id")
    op.drop_column("messages", "sequence")
    op.drop_column("conversations", "summary_through_sequence")
    op.drop_column("conversations", "summary_version")
    op.drop_column("conversations", "chat_mode")
    op.drop_column("conversations", "instructions")
