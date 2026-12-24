"""ORM model for raw structural blocks extracted by document parsing."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base

if TYPE_CHECKING:
    from rag.models.normalized_block import NormalizedBlock
    from rag.models.parsed_document import ParsedDocument


class ParsedBlock(Base):
    """Ordered raw block extracted from a parsed document version."""

    __tablename__ = "parsed_blocks"
    __table_args__ = (
        UniqueConstraint(
            "parsed_document_id",
            "block_index",
            name="uq_parsed_blocks_doc_index",
        ),
        CheckConstraint("block_index >= 0", name="block_index_non_negative"),
        CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="page_number_positive",
        ),
    )

    parsed_block_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("parsed_documents.parsed_document_id", ondelete="RESTRICT"),
        nullable=False,
    )
    block_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(String(32), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    visual_status: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    block_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    parsed_document: Mapped[ParsedDocument] = relationship(back_populates="blocks")
    normalized_blocks: Mapped[list[NormalizedBlock]] = relationship(back_populates="parsed_block")


ParsedBlockRecord = ParsedBlock
