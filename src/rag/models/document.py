"""ORM model for persistent logical documents."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base, utc_now

if TYPE_CHECKING:
    from rag.models.dataset import Dataset
    from rag.models.document_version import DocumentVersion
    from rag.models.ingestion_item import IngestionItem


class Document(Base):
    """Persistent document identity scoped to a dataset and source identifier."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("dataset_id", "source_id", name="uq_documents_dataset_id_source_id"),
        Index("ix_documents_dataset_id_is_active", "dataset_id", "is_active"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    dataset_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("datasets.dataset_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(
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
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )

    dataset: Mapped[Dataset] = relationship(back_populates="documents")
    versions: Mapped[list[DocumentVersion]] = relationship(
        back_populates="document",
        order_by="DocumentVersion.version_number",
    )
    ingestion_items: Mapped[list[IngestionItem]] = relationship(back_populates="document")
