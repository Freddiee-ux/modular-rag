"""SQLAlchemy ORM models registered on the shared declarative Base."""

from rag.models.base import Base
from rag.models.chunk import Chunk, ChunkSet
from rag.models.dataset import Dataset
from rag.models.document import Document
from rag.models.document_version import DocumentVersion
from rag.models.ingestion_item import IngestionItem
from rag.models.ingestion_run import IngestionRun
from rag.models.normalized_block import NormalizedBlock, NormalizedBlockRecord
from rag.models.parsed_block import ParsedBlock, ParsedBlockRecord
from rag.models.parsed_document import ParsedDocument, ParsedDocumentRecord
from rag.models.quality_assessment import (
    DocumentQualityAssessment,
    DocumentQualityAssessmentRecord,
)

__all__ = [
    "Base",
    "Chunk",
    "ChunkSet",
    "Dataset",
    "Document",
    "DocumentQualityAssessment",
    "DocumentQualityAssessmentRecord",
    "DocumentVersion",
    "IngestionItem",
    "IngestionRun",
    "NormalizedBlock",
    "NormalizedBlockRecord",
    "ParsedBlock",
    "ParsedBlockRecord",
    "ParsedDocument",
    "ParsedDocumentRecord",
]
