"""Agregar tono conversacional configurable (response_style) a projects.

Revision ID: a9c4e2f8b103
Revises: f7b3d9e1a450
Create Date: 2026-11-26 22:55:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a9c4e2f8b103"
down_revision = "f7b3d9e1a450"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column(
            "response_style",
            sa.String(length=32),
            nullable=False,
            server_default="warm",
        ),
    )


def downgrade() -> None:
    op.drop_column("projects", "response_style")
