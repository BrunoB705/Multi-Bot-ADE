"""hacer_proveedores_globales

Revision ID: f8a1b2c3d4e5
Revises: e2f5a9c1d408
Create Date: 2026-11-29 21:36:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f8a1b2c3d4e5"
down_revision: str | None = "e2f5a9c1d408"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.drop_constraint(
            "provider_connections_project_id_fkey",
            "provider_connections",
            type_="foreignkey",
        )
        op.alter_column(
            "provider_connections",
            "project_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
        op.create_foreign_key(
            "provider_connections_project_id_fkey",
            "provider_connections",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="SET NULL",
        )
    else:
        with op.batch_alter_table("provider_connections") as batch_op:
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
            "provider_connections_project_id_fkey",
            "provider_connections",
            type_="foreignkey",
        )
        op.alter_column(
            "provider_connections",
            "project_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
        op.create_foreign_key(
            "provider_connections_project_id_fkey",
            "provider_connections",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
    else:
        with op.batch_alter_table("provider_connections") as batch_op:
            batch_op.alter_column(
                "project_id",
                existing_type=sa.String(length=36),
                nullable=False,
            )
