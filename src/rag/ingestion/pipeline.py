"""Dataset-agnostic ingestion pipeline orchestration skeleton."""

from __future__ import annotations

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.adapters.base import BaseAdapter
from rag.ingestion.repository import IngestionRepository
from rag.ingestion.schemas import IngestionReport
from rag.ingestion.storage import LocalRawStorage


class IngestionPipeline:
    """Coordinates dataset-agnostic document discovery, validation, versioning, and registration.

    Planned execution sequence:
    1. Register or verify dataset metadata and open an ``IngestionRun`` with a config snapshot.
    2. Discover candidate ``SourceDocument`` records via the configured ``BaseAdapter``.
    3. Validate each discovered document without letting invalid files look like deletions.
    4. Compute streaming SHA-256 content hashes for valid documents.
    5. Compare against the document registry to classify ``NEW``, ``UNCHANGED``, ``MODIFIED``,
       or ``REACTIVATED`` documents while preserving stable ``(dataset_id, source_id)`` identity.
    6. Copy new or modified raw files into immutable versioned ``LocalRawStorage`` and clean up
       incomplete writes if hashing or database persistence fails.
    7. Persist document, version, and per-item ingestion outcomes via ``IngestionRepository``.
    8. Only after a complete, error-free source scan, mark absent active documents as inactive
       (``DELETED``) while preserving all historical versions and raw files.
    9. Finalize the ingestion run status and return an ``IngestionReport``.
    """

    def __init__(
        self,
        config: DatasetPipelineConfig,
        adapter: BaseAdapter,
        repository: IngestionRepository,
        storage: LocalRawStorage,
    ) -> None:
        self.config = config
        self.adapter = adapter
        self.repository = repository
        self.storage = storage

    def run(self) -> IngestionReport:
        """Execute the end-to-end ingestion workflow for the configured dataset."""
        raise NotImplementedError("IngestionPipeline.run is not implemented yet.")
