"""PostgreSQL repository skeleton for document registry and ingestion history."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.schemas import IngestionReport, IngestionResult, IngestionRunStatus
from rag.models import Dataset, Document, DocumentVersion, IngestionItem, IngestionRun


class IngestionRepository:
    """Encapsulates all SQLAlchemy persistence operations for ingestion and document registry."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def register_dataset(self, config: DatasetPipelineConfig) -> Dataset:
        """Create or update a registered dataset record from validated configuration."""
        raise NotImplementedError("IngestionRepository.register_dataset is not implemented yet.")

    def start_ingestion_run(
        self,
        dataset_id: str,
        config_snapshot: dict[str, Any],
    ) -> IngestionRun:
        """Create a new ``IngestionRun`` record with ``RUNNING`` status."""
        raise NotImplementedError("IngestionRepository.start_ingestion_run is not implemented yet.")

    def find_document(self, dataset_id: str, source_id: str) -> Document | None:
        """Look up a document by its unique ``(dataset_id, source_id)`` identity."""
        raise NotImplementedError("IngestionRepository.find_document is not implemented yet.")

    def get_latest_document_version(self, document_id: uuid.UUID) -> DocumentVersion | None:
        """Return the highest-numbered ``DocumentVersion`` for a document, if any."""
        raise NotImplementedError(
            "IngestionRepository.get_latest_document_version is not implemented yet."
        )

    def get_document_version(self, version_id: uuid.UUID) -> DocumentVersion | None:
        """Retrieve a specific ``DocumentVersion`` by its UUID."""
        raise NotImplementedError(
            "IngestionRepository.get_document_version is not implemented yet."
        )

    def create_document(
        self,
        dataset_id: str,
        source_id: str,
        file_name: str,
    ) -> Document:
        """Insert a new active ``Document`` identity record."""
        raise NotImplementedError("IngestionRepository.create_document is not implemented yet.")

    def create_document_version(
        self,
        document_id: uuid.UUID,
        version_number: int,
        content_hash: str,
        storage_path: str,
        file_size: int,
        file_type: str,
        metadata: dict[str, Any],
    ) -> DocumentVersion:
        """Insert an immutable ``DocumentVersion`` record for an existing document."""
        raise NotImplementedError(
            "IngestionRepository.create_document_version is not implemented yet."
        )

    def record_ingestion_item(
        self,
        run_id: uuid.UUID,
        result: IngestionResult,
    ) -> IngestionItem:
        """Persist a per-document processing outcome for an ingestion run."""
        raise NotImplementedError(
            "IngestionRepository.record_ingestion_item is not implemented yet."
        )

    def mark_documents_inactive(
        self,
        dataset_id: str,
        document_ids: Sequence[uuid.UUID],
    ) -> int:
        """Logically deactivate documents absent from a completed source inventory."""
        raise NotImplementedError(
            "IngestionRepository.mark_documents_inactive is not implemented yet."
        )

    def reactivate_document(self, document_id: uuid.UUID) -> Document:
        """Restore a previously inactive document back to active status."""
        raise NotImplementedError("IngestionRepository.reactivate_document is not implemented yet.")

    def finish_ingestion_run(
        self,
        run_id: uuid.UUID,
        status: IngestionRunStatus,
        finished_at: datetime | None = None,
    ) -> IngestionRun:
        """Finalize an ingestion run with its terminal status and completion timestamp."""
        raise NotImplementedError(
            "IngestionRepository.finish_ingestion_run is not implemented yet."
        )

    def mark_ingestion_run_failed(
        self,
        run_id: uuid.UUID,
        finished_at: datetime | None = None,
    ) -> IngestionRun:
        """Mark an ingestion run as ``FAILED`` when a fatal execution error occurs."""
        raise NotImplementedError(
            "IngestionRepository.mark_ingestion_run_failed is not implemented yet."
        )

    def get_ingestion_report(self, run_id: uuid.UUID) -> IngestionReport:
        """Aggregate run metadata and item outcomes into an ``IngestionReport``."""
        raise NotImplementedError(
            "IngestionRepository.get_ingestion_report is not implemented yet."
        )
