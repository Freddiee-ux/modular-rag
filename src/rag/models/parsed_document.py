"""ORM model for parsed document provenance and execution records."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base, utc_now

if TYPE_CHECKING:
    from rag.models.document_version import DocumentVersion
    from rag.models.parsed_block import ParsedBlock
    from rag.models.quality_assessment import DocumentQualityAssessment


class ParsedDocument(Base):
    """Persisted parse run output tied to a document version and parser configuration."""

    __tablename__ = "parsed_documents"
    __table_args__ = (
        Index(
            "uq_parsed_documents_current_profile",
            "version_id",
            "parser_name",
            "parser_version",
            "parser_config_hash",
            unique=True,
            postgresql_where=text("is_current = true"),
        ),
        CheckConstraint("duration_ms >= 0", name="duration_ms_non_negative"),
        Index("ix_parsed_documents_version_id", "version_id"),
        Index("ix_parsed_documents_status", "status"),
    )

    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("document_versions.version_id", ondelete="RESTRICT"),
        nullable=False,
    )
    parser_name: Mapped[str] = mapped_column(String(128), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    detected_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    visual_limitations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    version: Mapped[DocumentVersion] = relationship()
    blocks: Mapped[list[ParsedBlock]] = relationship(
        back_populates="parsed_document",
        order_by="ParsedBlock.block_index",
    )
    quality_assessments: Mapped[list[DocumentQualityAssessment]] = relationship(
        back_populates="parsed_document",
        order_by="DocumentQualityAssessment.created_at",
    )


ParsedDocumentRecord = ParsedDocument
