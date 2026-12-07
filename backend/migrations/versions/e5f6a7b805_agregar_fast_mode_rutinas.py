"""agregar_fast_mode_rutinas

Revision ID: e5f6a7b805
Revises: d4e5f6a704
Create Date: 2026-12-06 21:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f6a7b805"
down_revision: str | None = "d4e5f6a704"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "routines",
        sa.Column("fast_mode", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "global_routines",
        sa.Column("fast_mode", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("global_routines", "fast_mode")
    op.drop_column("routines", "fast_mode")
