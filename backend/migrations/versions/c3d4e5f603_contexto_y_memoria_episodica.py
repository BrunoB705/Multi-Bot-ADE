"""contexto_y_memoria_episodica

Revision ID: c3d4e5f603
Revises: b2c3d4e502
Create Date: 2026-12-01 22:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f603"
down_revision: str | None = "b2c3d4e502"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_profiles",
        sa.Column("context_window_tokens", sa.Integer(), nullable=True),
    )
    op.create_table(
        "agent_episodic_notes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("agent_id", sa.String(length=36), nullable=False),
        sa.Column("date_key", sa.String(length=10), nullable=False),
        sa.Column("summary_md", sa.Text(), nullable=False),
        sa.Column("source_run_ids_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agent_profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_id", "date_key", name="uq_agent_episodic_date"),
    )
    op.create_index(
        "ix_agent_episodic_notes_project_id",
        "agent_episodic_notes",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_episodic_notes_agent_id",
        "agent_episodic_notes",
        ["agent_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_agent_episodic_notes_agent_id", table_name="agent_episodic_notes")
    op.drop_index("ix_agent_episodic_notes_project_id", table_name="agent_episodic_notes")
    op.drop_table("agent_episodic_notes")
    op.drop_column("agent_profiles", "context_window_tokens")
