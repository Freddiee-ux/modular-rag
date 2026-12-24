"""Persist versioned chunk sets and their source spans."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_chunking_schema"
down_revision = "0003_parsing_norm_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chunk_sets",
        sa.Column("chunk_set_id", sa.Uuid(), primary_key=True),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("parsed_document_id", sa.Uuid(), nullable=False),
        sa.Column("assessment_id", sa.Uuid(), nullable=False),
        sa.Column("normalization_version", sa.String(64), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("configuration", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["version_id"], ["document_versions.version_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parsed_document_id"], ["parsed_documents.parsed_document_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["assessment_id"], ["document_quality_assessments.assessment_id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("parsed_document_id", "normalization_version", "config_hash"),
        sa.UniqueConstraint("chunk_set_id", "version_id"),
    )
    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.Uuid(), primary_key=True),
        sa.Column("chunk_set_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("encoder_token_count", sa.Integer(), nullable=False),
        sa.Column("source_spans", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chunk_set_id", "version_id"],
            ["chunk_sets.chunk_set_id", "chunk_sets.version_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("chunk_set_id", "chunk_index"),
        sa.CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        sa.CheckConstraint(
            "token_count > 0 AND encoder_token_count > 0", name="token_counts_positive"
        ),
    )


def downgrade() -> None:
    op.drop_table("chunks")
    op.drop_table("chunk_sets")
