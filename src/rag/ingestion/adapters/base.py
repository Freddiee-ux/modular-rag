"""Abstract base contract for dataset-specific ingestion adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.schemas import SourceDocument


class BaseAdapter(ABC):
    """Dataset adapter interface isolating dataset-specific discovery and metadata rules."""

    def __init__(self, config: DatasetPipelineConfig) -> None:
        self.config = config

    @abstractmethod
    def discover(self) -> Iterator[SourceDocument]:
        """Discover source documents and yield standardized ``SourceDocument`` records."""
