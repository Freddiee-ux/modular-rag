"""Ingestion contracts, adapters, storage, repository, and pipeline modules."""

from rag.ingestion.adapters import (
    ADAPTER_REGISTRY,
    BaseAdapter,
    GenericAdapter,
    JOSSAdapter,
    get_adapter,
)
from rag.ingestion.discovery import discover_local_files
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
    "ADAPTER_REGISTRY",
    "BaseAdapter",
    "ChangeType",
    "GenericAdapter",
    "IngestionItemStatus",
    "IngestionPipeline",
    "IngestionReport",
    "IngestionRepository",
    "IngestionResult",
    "IngestionRunStatus",
    "JOSSAdapter",
    "LocalRawStorage",
    "SourceDocument",
    "calculate_file_hash",
    "discover_local_files",
    "get_adapter",
    "validate_document",
]
