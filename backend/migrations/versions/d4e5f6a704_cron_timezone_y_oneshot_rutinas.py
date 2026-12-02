"""cron_timezone_y_oneshot_rutinas

Revision ID: d4e5f6a704
Revises: c3d4e5f603
Create Date: 2026-12-01 22:36:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a704"
down_revision: str | None = "c3d4e5f603"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "routines",
        sa.Column("schedule_type", sa.String(length=24), server_default="interval", nullable=False),
    )
    op.add_column(
        "routines",
        sa.Column("cron_expression", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "routines",
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
    )
    op.add_column(
        "routines",
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "routines",
        sa.Column("disable_after_run", sa.Boolean(), server_default=sa.false(), nullable=False),
    )

    op.add_column(
        "global_routines",
        sa.Column("schedule_type", sa.String(length=24), server_default="interval", nullable=False),
    )
    op.add_column(
        "global_routines",
        sa.Column("cron_expression", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "global_routines",
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("global_routines", "timezone")
    op.drop_column("global_routines", "cron_expression")
    op.drop_column("global_routines", "schedule_type")
    op.drop_column("routines", "disable_after_run")
    op.drop_column("routines", "run_at")
    op.drop_column("routines", "timezone")
    op.drop_column("routines", "cron_expression")
    op.drop_column("routines", "schedule_type")
