"""Journal of Open Source Software (JOSS) dataset adapter skeleton."""

from __future__ import annotations

from collections.abc import Iterator

from rag.ingestion.adapters.base import BaseAdapter
from rag.ingestion.schemas import SourceDocument


class JOSSAdapter(BaseAdapter):
    """Dataset adapter isolating JOSS-specific discovery and metadata extraction."""

    def discover(self) -> Iterator[SourceDocument]:
        """Discover JOSS source documents and yield standardized ``SourceDocument`` records."""
        raise NotImplementedError("JOSSAdapter.discover is not implemented yet.")
