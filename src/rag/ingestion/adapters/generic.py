"""Generic local filesystem dataset adapter skeleton."""

from __future__ import annotations

from collections.abc import Iterator

from rag.ingestion.adapters.base import BaseAdapter
from rag.ingestion.schemas import SourceDocument


class GenericAdapter(BaseAdapter):
    """Dataset adapter for standard local document collections without domain assumptions."""

    def discover(self) -> Iterator[SourceDocument]:
        """Discover local documents and yield standardized ``SourceDocument`` records."""
        raise NotImplementedError("GenericAdapter.discover is not implemented yet.")
