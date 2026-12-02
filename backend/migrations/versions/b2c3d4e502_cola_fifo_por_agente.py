"""cola_fifo_por_agente

Revision ID: b2c3d4e502
Revises: a1b2c3d4e501
Create Date: 2026-12-01 22:25:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e502"
down_revision: str | None = "a1b2c3d4e501"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_profiles",
        sa.Column("queue_paused", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "job_queue",
        sa.Column("agent_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "job_queue",
        sa.Column("priority", sa.Integer(), server_default="100", nullable=False),
    )
    op.create_index("ix_job_queue_agent_id", "job_queue", ["agent_id"], unique=False)
    op.create_index("ix_job_queue_priority", "job_queue", ["priority"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_job_queue_priority", table_name="job_queue")
    op.drop_index("ix_job_queue_agent_id", table_name="job_queue")
    op.drop_column("job_queue", "priority")
    op.drop_column("job_queue", "agent_id")
    op.drop_column("agent_profiles", "queue_paused")
