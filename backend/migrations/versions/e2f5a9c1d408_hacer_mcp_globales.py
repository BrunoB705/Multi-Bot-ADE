"""hacer_mcp_globales

Revision ID: e2f5a9c1d408
Revises: d1e4f8a2b903
Create Date: 2026-11-28 16:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2f5a9c1d408"
down_revision: str | None = "d1e4f8a2b903"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.drop_constraint(
            "mcp_server_configs_project_id_fkey",
            "mcp_server_configs",
            type_="foreignkey",
        )
        op.alter_column(
            "mcp_server_configs",
            "project_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
        op.create_foreign_key(
            "mcp_server_configs_project_id_fkey",
            "mcp_server_configs",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("mcp_server_configs") as batch_op:
            batch_op.alter_column(
                "project_id",
                existing_type=sa.String(length=36),
                nullable=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.drop_constraint(
            "mcp_server_configs_project_id_fkey",
            "mcp_server_configs",
            type_="foreignkey",
        )
        op.alter_column(
            "mcp_server_configs",
            "project_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
        op.create_foreign_key(
            "mcp_server_configs_project_id_fkey",
            "mcp_server_configs",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
    else:
        with op.batch_alter_table("mcp_server_configs") as batch_op:
            batch_op.alter_column(
                "project_id",
                existing_type=sa.String(length=36),
                nullable=False,
            )
