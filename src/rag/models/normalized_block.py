"""ORM model for normalized block text and span provenance mappings."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base, utc_now

if TYPE_CHECKING:
    from rag.models.parsed_block import ParsedBlock


class NormalizedBlock(Base):
    """Normalized representation of a parsed block under a specific rule version."""

    __tablename__ = "normalized_blocks"
    __table_args__ = (
        UniqueConstraint(
            "parsed_block_id",
            "normalization_version",
            name="uq_normalized_blocks_block_norm_version",
        ),
        Index("ix_normalized_blocks_norm_version", "normalization_version"),
    )

    normalized_block_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    parsed_block_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("parsed_blocks.parsed_block_id", ondelete="RESTRICT"),
        nullable=False,
    )
    normalization_version: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    span_map: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    parsed_block: Mapped[ParsedBlock] = relationship(back_populates="normalized_blocks")


NormalizedBlockRecord = NormalizedBlock
