"""etapa2_mcp_stdio_webhooks_y_library

Revision ID: a9b8c7d6e5f4
Revises: f8a1b2c3d4e5
Create Date: 2026-12-12 20:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9b8c7d6e5f4"
down_revision: str | None = "f8a1b2c3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        has_vec = bind.execute(
            sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        ).scalar_one_or_none()
        if has_vec:
            op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 1. MCP stdio en mcp_server_configs
    if dialect == "postgresql":
        op.alter_column(
            "mcp_server_configs",
            "url",
            existing_type=sa.String(length=512),
            nullable=True,
        )
    else:
        with op.batch_alter_table("mcp_server_configs") as batch_op:
            batch_op.alter_column(
                "url",
                existing_type=sa.String(length=512),
                nullable=True,
            )

    op.add_column(
        "mcp_server_configs",
        sa.Column("command", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "mcp_server_configs",
        sa.Column("args_json", sa.JSON(), server_default="[]", nullable=False),
    )
    op.add_column(
        "mcp_server_configs",
        sa.Column("env_json", sa.JSON(), server_default="{}", nullable=False),
    )
    op.add_column(
        "mcp_server_configs",
        sa.Column("env_secret_refs_json", sa.JSON(), server_default="{}", nullable=False),
    )

    # 2. Webhooks en workflows
    op.add_column(
        "workflows",
        sa.Column("webhook_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "workflows",
        sa.Column("webhook_token_hash", sa.String(length=128), nullable=True),
    )

    # 3. Embeddings en memoria y diario episódico
    op.add_column(
        "agent_memory_entries",
        sa.Column("embedding_json", sa.JSON(), nullable=True),
    )
    op.add_column(
        "agent_episodic_notes",
        sa.Column("embedding_json", sa.JSON(), nullable=True),
    )

    # 4. Tablas LibraryDocument y LibraryChunk
    op.create_table(
        "library_documents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("file_path", sa.String(length=512), nullable=True),
        sa.Column("mime_type", sa.String(length=120), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_library_documents_project_id", "library_documents", ["project_id"], unique=False
    )

    op.create_table(
        "library_chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_estimate", sa.Integer(), nullable=False),
        sa.Column("embedding_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["library_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_library_chunks_document_id", "library_chunks", ["document_id"], unique=False
    )
    op.create_index(
        "ix_library_chunks_project_id", "library_chunks", ["project_id"], unique=False
    )
    if dialect == "postgresql":
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_library_chunks_fts "
            "ON library_chunks USING gin (to_tsvector('simple', content))"
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_library_chunks_fts")

    op.drop_index("ix_library_chunks_project_id", table_name="library_chunks")
    op.drop_index("ix_library_chunks_document_id", table_name="library_chunks")
    op.drop_table("library_chunks")
    op.drop_index("ix_library_documents_project_id", table_name="library_documents")
    op.drop_table("library_documents")

    op.drop_column("agent_episodic_notes", "embedding_json")
    op.drop_column("agent_memory_entries", "embedding_json")
    op.drop_column("workflows", "webhook_token_hash")
    op.drop_column("workflows", "webhook_enabled")

    op.drop_column("mcp_server_configs", "env_secret_refs_json")
    op.drop_column("mcp_server_configs", "env_json")
    op.drop_column("mcp_server_configs", "args_json")
    op.drop_column("mcp_server_configs", "command")
    if dialect == "postgresql":
        op.alter_column(
            "mcp_server_configs",
            "url",
            existing_type=sa.String(length=512),
            nullable=False,
        )
    else:
        with op.batch_alter_table("mcp_server_configs") as batch_op:
            batch_op.alter_column(
                "url",
                existing_type=sa.String(length=512),
                nullable=False,
            )
