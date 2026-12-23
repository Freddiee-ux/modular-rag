"""PostgreSQL repository for document registry and ingestion history."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, aliased

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.schemas import (
    ChangeType,
    IngestionItemStatus,
    IngestionReport,
    IngestionResult,
    IngestionRunStatus,
)
from rag.models import Dataset, Document, DocumentVersion, IngestionItem, IngestionRun
from rag.models.base import utc_now


class IngestionRepository:
    """Encapsulates all SQLAlchemy persistence operations for ingestion and document registry."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def register_dataset(self, config: DatasetPipelineConfig) -> Dataset:
        """Create or update a registered dataset record from validated configuration."""
        dataset = self.get_dataset(config.dataset.id)
        if dataset is None:
            dataset = Dataset(dataset_id=config.dataset.id)
            self.session.add(dataset)
        dataset.name = config.dataset.name
        dataset.configuration = config.model_dump(mode="json")
        self.session.flush()
        return dataset

    def get_dataset(self, dataset_id: str) -> Dataset | None:
        """Look up a registered dataset without altering its configuration."""
        return self.session.get(Dataset, dataset_id)

    def list_datasets(self) -> list[Dataset]:
        """Return registered datasets for cross-dataset path validation."""
        return list(self.session.scalars(select(Dataset).order_by(Dataset.dataset_id)))

    def start_ingestion_run(
        self,
        dataset_id: str,
        config_snapshot: dict[str, Any],
    ) -> IngestionRun:
        """Create a new ``IngestionRun`` record with ``RUNNING`` status."""
        run = IngestionRun(
            dataset_id=dataset_id,
            status=IngestionRunStatus.RUNNING.value,
            config_snapshot=config_snapshot,
        )
        self.session.add(run)
        self.session.flush()
        return run

    def find_document(self, dataset_id: str, source_id: str) -> Document | None:
        """Look up a document by its unique ``(dataset_id, source_id)`` identity."""
        return self.session.scalars(
            select(Document).where(
                Document.dataset_id == dataset_id, Document.source_id == source_id
            )
        ).one_or_none()

    def list_active_documents(self, dataset_id: str) -> list[Document]:
        """List active identities for reconciling a completed scan."""
        return list(
            self.session.scalars(
                select(Document)
                .where(Document.dataset_id == dataset_id, Document.is_active)
                .order_by(Document.source_id)
            )
        )

    def get_latest_document_version(self, document_id: uuid.UUID) -> DocumentVersion | None:
        """Return the highest-numbered ``DocumentVersion`` for a document, if any."""
        return self.session.scalar(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_number.desc())
            .limit(1)
        )

    def get_document_version(self, version_id: uuid.UUID) -> DocumentVersion | None:
        """Retrieve a specific ``DocumentVersion`` by its UUID."""
        return self.session.get(DocumentVersion, version_id)

    def storage_path_is_referenced(self, storage_path: str) -> bool:
        """Check all registered history before removing any uncommitted copy."""
        return bool(
            self.session.scalar(
                select(
                    select(DocumentVersion.version_id)
                    .where(DocumentVersion.storage_path == storage_path)
                    .exists()
                )
            )
        )

    def find_content_duplicates(
        self, dataset_id: str, document_id: uuid.UUID, content_hash: str
    ) -> list[str]:
        """List other active sources whose latest version has the same content."""
        newer = aliased(DocumentVersion)
        has_newer = (
            select(newer.version_id)
            .where(
                newer.document_id == DocumentVersion.document_id,
                newer.version_number > DocumentVersion.version_number,
            )
            .exists()
        )
        return list(
            self.session.scalars(
                select(Document.source_id)
                .join(DocumentVersion)
                .where(
                    Document.dataset_id == dataset_id,
                    Document.is_active,
                    Document.document_id != document_id,
                    DocumentVersion.content_hash == content_hash,
                    ~has_newer,
                )
                .order_by(Document.source_id)
            )
        )

    def create_document(
        self,
        dataset_id: str,
        source_id: str,
        file_name: str,
    ) -> Document:
        """Insert a new active ``Document`` identity record."""
        document = Document(dataset_id=dataset_id, source_id=source_id, file_name=file_name)
        self.session.add(document)
        self.session.flush()
        return document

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
        version = DocumentVersion(
            document_id=document_id,
            version_number=version_number,
            content_hash=content_hash,
            storage_path=storage_path,
            file_size=file_size,
            file_type=file_type,
            document_metadata=metadata,
        )
        self.session.add(version)
        self.session.flush()
        return version

    def record_ingestion_item(
        self,
        run_id: uuid.UUID,
        result: IngestionResult,
    ) -> IngestionItem:
        """Persist a per-document processing outcome for an ingestion run."""
        run = self._get_running_run(run_id)
        if result.document_id is not None:
            document = self.session.get(Document, result.document_id)
            if (
                document is None
                or document.dataset_id != run.dataset_id
                or document.source_id != result.source_id
            ):
                raise ValueError("Ingestion item document does not match its dataset and source.")
        if result.version_id is not None:
            version = self.get_document_version(result.version_id)
            if version is None or version.document_id != result.document_id:
                raise ValueError("Ingestion item version does not belong to its document.")

        item = IngestionItem(
            run_id=run_id,
            document_id=result.document_id,
            version_id=result.version_id,
            source_id=result.source_id,
            change_type=result.change_type.value if result.change_type is not None else None,
            status=result.status.value,
            error_message=result.error_message,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def mark_documents_inactive(
        self,
        dataset_id: str,
        document_ids: Sequence[uuid.UUID],
    ) -> int:
        """Logically deactivate documents absent from a completed source inventory."""
        if not document_ids:
            return 0
        changed = self.session.scalars(
            update(Document)
            .where(
                Document.dataset_id == dataset_id,
                Document.document_id.in_(document_ids),
                Document.is_active,
            )
            .values(is_active=False)
            .returning(Document.document_id)
        )
        return len(changed.all())

    def reactivate_document(self, document_id: uuid.UUID) -> Document:
        """Restore a previously inactive document back to active status."""
        document = self.session.get(Document, document_id)
        if document is None:
            raise ValueError("Document does not exist.")
        document.is_active = True
        self.session.flush()
        return document

    def finish_ingestion_run(
        self,
        run_id: uuid.UUID,
        status: IngestionRunStatus,
        finished_at: datetime | None = None,
    ) -> IngestionRun:
        """Finalize an ingestion run with its terminal status and completion timestamp."""
        if status == IngestionRunStatus.RUNNING:
            raise ValueError("Cannot finish an ingestion run with RUNNING status.")
        run = self._get_running_run(run_id)
        run.status = status.value
        run.finished_at = finished_at if finished_at is not None else utc_now()
        self.session.flush()
        return run

    def mark_ingestion_run_failed(
        self,
        run_id: uuid.UUID,
        finished_at: datetime | None = None,
    ) -> IngestionRun:
        """Mark an ingestion run as ``FAILED`` when a fatal execution error occurs."""
        return self.finish_ingestion_run(run_id, IngestionRunStatus.FAILED, finished_at)

    def get_ingestion_report(self, run_id: uuid.UUID) -> IngestionReport:
        """Aggregate run metadata and item outcomes into an ``IngestionReport``."""
        run = self._get_run(run_id)
        report = IngestionReport(
            run_id=run.run_id,
            dataset_id=run.dataset_id,
            status=IngestionRunStatus(run.status),
            started_at=run.started_at,
            finished_at=run.finished_at,
        )
        has_version = IngestionItem.version_id.is_not(None)
        counts = self.session.execute(
            select(IngestionItem.change_type, IngestionItem.status, has_version, func.count())
            .where(IngestionItem.run_id == run_id)
            .group_by(IngestionItem.change_type, IngestionItem.status, has_version)
        )
        for change, status, version_present, count in counts:
            if change != ChangeType.DELETED:
                report.discovered += count
            if status == IngestionItemStatus.FAILED:
                report.failed += count
                continue
            if change:
                counter = ChangeType(change).value.lower()
                setattr(report, counter, getattr(report, counter) + count)
            if change != ChangeType.DELETED and version_present:
                report.ready_for_parsing += count
        return report

    def _get_run(self, run_id: uuid.UUID) -> IngestionRun:
        run = self.session.get(IngestionRun, run_id)
        if run is None:
            raise ValueError("Ingestion run does not exist.")
        return run

    def _get_running_run(self, run_id: uuid.UUID) -> IngestionRun:
        run = self._get_run(run_id)
        if run.status != IngestionRunStatus.RUNNING:
            raise ValueError("Ingestion run is already finished.")
        return run
