"""ORM model for append-only document quality gate assessments."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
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
    from rag.models.parsed_document import ParsedDocument


class DocumentQualityAssessment(Base):
    """Append-only quality gate decision for a parsed document and normalization version."""

    __tablename__ = "document_quality_assessments"
    __table_args__ = (
        Index(
            "ix_quality_assessments_parsed_doc_norm_current",
            "parsed_document_id",
            "normalization_version",
            "is_current",
        ),
        Index(
            "uq_quality_assessments_parsed_doc_norm_current",
            "parsed_document_id",
            "normalization_version",
            unique=True,
            postgresql_where=text("is_current = true"),
        ),
    )

    assessment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "parsed_documents.parsed_document_id",
            name="fk_quality_assessments_parsed_document_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    normalization_version: Mapped[str] = mapped_column(String(64), nullable=False)
    quality_config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_assessment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "document_quality_assessments.assessment_id",
            name="fk_quality_assessments_parent_assessment_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    parsed_document: Mapped[ParsedDocument] = relationship(back_populates="quality_assessments")
    parent_assessment: Mapped[DocumentQualityAssessment | None] = relationship(
        remote_side=[assessment_id],
    )


DocumentQualityAssessmentRecord = DocumentQualityAssessment
