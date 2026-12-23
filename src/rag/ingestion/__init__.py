"""Local document discovery, ingestion contracts, and pipeline components."""

from rag.ingestion.discovery import discover_local_files, source_document
from rag.ingestion.hashing import calculate_file_hash
from rag.ingestion.pipeline import IngestionPipeline
from rag.ingestion.repository import IngestionRepository
from rag.ingestion.schemas import (
    ChangeType,
    IngestionItemStatus,
    IngestionReport,
    IngestionResult,
    IngestionRunStatus,
    SourceDocument,
)
from rag.ingestion.storage import LocalRawStorage
from rag.ingestion.validation import validate_document

__all__ = [
    "ChangeType",
    "IngestionItemStatus",
    "IngestionPipeline",
    "IngestionReport",
    "IngestionRepository",
    "IngestionResult",
    "IngestionRunStatus",
    "LocalRawStorage",
    "SourceDocument",
    "calculate_file_hash",
    "discover_local_files",
    "source_document",
    "validate_document",
]
