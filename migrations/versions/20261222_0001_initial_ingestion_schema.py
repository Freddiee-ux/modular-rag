"""Create initial ingestion and document registry tables.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22 12:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create datasets, documents, document_versions, ingestion_runs, and ingestion_items."""
    op.create_table(
        "datasets",
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("adapter", sa.String(length=64), nullable=False),
        sa.Column("configuration", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("dataset_id", name="pk_datasets"),
    )

    op.create_table(
        "documents",
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.dataset_id"],
            name="fk_documents_dataset_id_datasets",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("document_id", name="pk_documents"),
        sa.UniqueConstraint(
            "dataset_id",
            "source_id",
            name="uq_documents_dataset_id_source_id",
        ),
    )
    op.create_index(
        "ix_documents_dataset_id_is_active",
        "documents",
        ["dataset_id", "is_active"],
        unique=False,
    )

    op.create_table(
        "document_versions",
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_type", sa.String(length=64), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "file_size >= 0",
            name="ck_document_versions_file_size_non_negative",
        ),
        sa.CheckConstraint(
            "version_number > 0",
            name="ck_document_versions_version_number_positive",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.document_id"],
            name="fk_document_versions_document_id_documents",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("version_id", name="pk_document_versions"),
        sa.UniqueConstraint(
            "document_id",
            "version_number",
            name="uq_document_versions_document_id_version_number",
        ),
    )
    op.create_index(
        "ix_document_versions_content_hash",
        "document_versions",
        ["content_hash"],
        unique=False,
    )

    op.create_table(
        "ingestion_runs",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("config_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.dataset_id"],
            name="fk_ingestion_runs_dataset_id_datasets",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_ingestion_runs"),
    )
    op.create_index(
        "ix_ingestion_runs_dataset_id_started_at",
        "ingestion_runs",
        ["dataset_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_runs_status",
        "ingestion_runs",
        ["status"],
        unique=False,
    )

    op.create_table(
        "ingestion_items",
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("change_type", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.document_id"],
            name="fk_ingestion_items_document_id_documents",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_runs.run_id"],
            name="fk_ingestion_items_run_id_ingestion_runs",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["document_versions.version_id"],
            name="fk_ingestion_items_version_id_document_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("item_id", name="pk_ingestion_items"),
    )
    op.create_index(
        "ix_ingestion_items_document_id",
        "ingestion_items",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_items_run_id_status",
        "ingestion_items",
        ["run_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_items_version_id",
        "ingestion_items",
        ["version_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop all five initial ingestion and document registry tables."""
    op.drop_index("ix_ingestion_items_version_id", table_name="ingestion_items")
    op.drop_index("ix_ingestion_items_run_id_status", table_name="ingestion_items")
    op.drop_index("ix_ingestion_items_document_id", table_name="ingestion_items")
    op.drop_table("ingestion_items")

    op.drop_index("ix_ingestion_runs_status", table_name="ingestion_runs")
    op.drop_index("ix_ingestion_runs_dataset_id_started_at", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")

    op.drop_index("ix_document_versions_content_hash", table_name="document_versions")
    op.drop_table("document_versions")

    op.drop_index("ix_documents_dataset_id_is_active", table_name="documents")
    op.drop_table("documents")

    op.drop_table("datasets")
