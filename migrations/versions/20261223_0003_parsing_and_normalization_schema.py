"""Create parsing, normalization, and document quality assessment tables.

Revision ID: 0003_parsing_norm_schema
Revises: 0002_remove_dataset_adapter
Create Date: 2026-12-23 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_parsing_norm_schema"
down_revision: str | Sequence[str] | None = "0002_remove_dataset_adapter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create parsed_documents, parsed_blocks, normalized_blocks, and quality assessments."""
    op.create_table(
        "parsed_documents",
        sa.Column("parsed_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parser_name", sa.String(length=128), nullable=False),
        sa.Column("parser_version", sa.String(length=64), nullable=False),
        sa.Column("parser_config_hash", sa.String(length=64), nullable=False),
        sa.Column("detected_format", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "visual_limitations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "duration_ms >= 0",
            name=op.f("ck_parsed_documents_duration_ms_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["document_versions.version_id"],
            name="fk_parsed_documents_version_id_document_versions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("parsed_document_id", name="pk_parsed_documents"),
        sa.UniqueConstraint(
            "version_id",
            "parser_name",
            "parser_version",
            "parser_config_hash",
            name="uq_parsed_documents_version_parser_config",
        ),
    )
    op.create_index(
        "ix_parsed_documents_version_id",
        "parsed_documents",
        ["version_id"],
        unique=False,
    )
    op.create_index(
        "ix_parsed_documents_status",
        "parsed_documents",
        ["status"],
        unique=False,
    )

    op.create_table(
        "parsed_blocks",
        sa.Column("parsed_block_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parsed_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("block_index", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(length=32), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("visual_status", sa.String(length=64), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "block_index >= 0",
            name=op.f("ck_parsed_blocks_block_index_non_negative"),
        ),
        sa.CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name=op.f("ck_parsed_blocks_page_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["parsed_document_id"],
            ["parsed_documents.parsed_document_id"],
            name="fk_parsed_blocks_parsed_document_id_parsed_documents",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("parsed_block_id", name="pk_parsed_blocks"),
        sa.UniqueConstraint(
            "parsed_document_id",
            "block_index",
            name="uq_parsed_blocks_doc_index",
        ),
    )

    op.create_table(
        "normalized_blocks",
        sa.Column("normalized_block_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parsed_block_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("normalization_version", sa.String(length=64), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column(
            "span_map",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["parsed_block_id"],
            ["parsed_blocks.parsed_block_id"],
            name="fk_normalized_blocks_parsed_block_id_parsed_blocks",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("normalized_block_id", name="pk_normalized_blocks"),
        sa.UniqueConstraint(
            "parsed_block_id",
            "normalization_version",
            name="uq_normalized_blocks_block_norm_version",
        ),
    )
    op.create_index(
        "ix_normalized_blocks_norm_version",
        "normalized_blocks",
        ["normalization_version"],
        unique=False,
    )

    op.create_table(
        "document_quality_assessments",
        sa.Column("assessment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parsed_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("normalization_version", sa.String(length=64), nullable=False),
        sa.Column("quality_config_hash", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column(
            "findings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("review_reason", sa.Text(), nullable=True),
        sa.Column("parent_assessment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "is_current",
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
        sa.ForeignKeyConstraint(
            ["parent_assessment_id"],
            ["document_quality_assessments.assessment_id"],
            name="fk_quality_assessments_parent_assessment_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["parsed_document_id"],
            ["parsed_documents.parsed_document_id"],
            name="fk_quality_assessments_parsed_document_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("assessment_id", name="pk_document_quality_assessments"),
    )
    op.create_index(
        "ix_quality_assessments_parsed_doc_norm_current",
        "document_quality_assessments",
        ["parsed_document_id", "normalization_version", "is_current"],
        unique=False,
    )
    op.create_index(
        "uq_quality_assessments_parsed_doc_norm_current",
        "document_quality_assessments",
        ["parsed_document_id", "normalization_version"],
        unique=True,
        postgresql_where=sa.text("is_current = true"),
    )


def downgrade() -> None:
    """Drop quality assessments, normalized blocks, parsed blocks, and parsed documents."""
    op.drop_index(
        "uq_quality_assessments_parsed_doc_norm_current",
        table_name="document_quality_assessments",
    )
    op.drop_index(
        "ix_quality_assessments_parsed_doc_norm_current",
        table_name="document_quality_assessments",
    )
    op.drop_table("document_quality_assessments")

    op.drop_index("ix_normalized_blocks_norm_version", table_name="normalized_blocks")
    op.drop_table("normalized_blocks")

    op.drop_table("parsed_blocks")

    op.drop_index("ix_parsed_documents_status", table_name="parsed_documents")
    op.drop_index("ix_parsed_documents_version_id", table_name="parsed_documents")
    op.drop_table("parsed_documents")
