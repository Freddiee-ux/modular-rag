"""ORM model for per-document ingestion execution outcomes."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base

if TYPE_CHECKING:
    from rag.models.document import Document
    from rag.models.document_version import DocumentVersion
    from rag.models.ingestion_run import IngestionRun


class IngestionItem(Base):
    """Per-source processing result recorded within an ingestion run."""

    __tablename__ = "ingestion_items"
    __table_args__ = (
        Index("ix_ingestion_items_run_id_status", "run_id", "status"),
        Index("ix_ingestion_items_document_id", "document_id"),
        Index("ix_ingestion_items_version_id", "version_id"),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ingestion_runs.run_id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.document_id", ondelete="RESTRICT"),
        nullable=True,
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("document_versions.version_id", ondelete="RESTRICT"),
        nullable=True,
    )
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    change_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped[IngestionRun] = relationship(back_populates="items")
    document: Mapped[Document | None] = relationship(back_populates="ingestion_items")
    version: Mapped[DocumentVersion | None] = relationship(back_populates="ingestion_items")
