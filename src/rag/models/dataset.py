"""ORM model for registered datasets."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.models.base import Base, utc_now

if TYPE_CHECKING:
    from rag.models.document import Document
    from rag.models.ingestion_run import IngestionRun


class Dataset(Base):
    """Registered dataset metadata and validated configuration."""

    __tablename__ = "datasets"

    dataset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    adapter: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    documents: Mapped[list[Document]] = relationship(back_populates="dataset")
    ingestion_runs: Mapped[list[IngestionRun]] = relationship(back_populates="dataset")
