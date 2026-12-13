"""agregar_dialogo_fluido_y_turn_director

Revision ID: e4a8c1d9f320
Revises: b4e92f1a8c31
Create Date: 2026-11-25 20:18:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e4a8c1d9f320"
down_revision: str | None = "b4e92f1a8c31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("turn_director_provider_connection_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "projects",
        sa.Column("turn_director_model_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "allow_agent_to_agent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "max_agent_hops",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("16"),
        ),
    )


def downgrade() -> None:
    op.drop_column("conversations", "max_agent_hops")
    op.drop_column("conversations", "allow_agent_to_agent")
    op.drop_column("projects", "turn_director_model_id")
    op.drop_column("projects", "turn_director_provider_connection_id")
