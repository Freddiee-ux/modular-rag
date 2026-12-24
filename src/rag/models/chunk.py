"""Versioned chunk sets and their ordered chunks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from rag.models.base import Base


class ChunkSet(Base):
    __tablename__ = "chunk_sets"
    __table_args__ = (
        UniqueConstraint("parsed_document_id", "normalization_version", "config_hash"),
        UniqueConstraint("chunk_set_id", "version_id"),
    )

    chunk_set_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_versions.version_id", ondelete="RESTRICT")
    )
    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parsed_documents.parsed_document_id", ondelete="RESTRICT")
    )
    assessment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_quality_assessments.assessment_id", ondelete="RESTRICT")
    )
    normalization_version: Mapped[str] = mapped_column(String(64))
    config_hash: Mapped[str] = mapped_column(String(64))
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["chunk_set_id", "version_id"],
            ["chunk_sets.chunk_set_id", "chunk_sets.version_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("chunk_set_id", "chunk_index"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        CheckConstraint(
            "token_count > 0 AND encoder_token_count > 0", name="token_counts_positive"
        ),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    chunk_set_id: Mapped[uuid.UUID]
    version_id: Mapped[uuid.UUID]
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int]
    encoder_token_count: Mapped[int]
    source_spans: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
