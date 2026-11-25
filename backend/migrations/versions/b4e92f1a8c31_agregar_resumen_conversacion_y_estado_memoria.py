"""agregar_resumen_conversacion_y_estado_memoria

Revision ID: b4e92f1a8c31
Revises: a3f81c2d7b40
Create Date: 2026-11-24 21:28:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4e92f1a8c31"
down_revision: str | None = "a3f81c2d7b40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("summary_text", sa.Text(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("summary_through_message_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "agent_memory_entries",
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="approved",
        ),
    )
    op.add_column(
        "agent_memory_entries",
        sa.Column(
            "source",
            sa.String(length=32),
            nullable=False,
            server_default="manual",
        ),
    )
    op.add_column(
        "agent_memory_entries",
        sa.Column("proposed_by_run_id", sa.String(length=36), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agent_memory_entries", "proposed_by_run_id")
    op.drop_column("agent_memory_entries", "source")
    op.drop_column("agent_memory_entries", "status")
    op.drop_column("conversations", "summary_through_message_id")
    op.drop_column("conversations", "summary_text")
