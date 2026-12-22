"""Generic local filesystem dataset adapter."""

from __future__ import annotations

from collections.abc import Iterator

from rag.ingestion.adapters.base import BaseAdapter
from rag.ingestion.discovery import NO_EXTENSION, discover_local_files
from rag.ingestion.schemas import SourceDocument


class GenericAdapter(BaseAdapter):
    """Dataset adapter for standard local document collections without domain assumptions."""

    def discover(self) -> Iterator[SourceDocument]:
        """Inventory local documents, using ``.no-extension`` for suffixless paths."""
        source = self.config.source
        for path in discover_local_files(source.path, recursive=source.recursive):
            yield SourceDocument(
                dataset_id=self.config.dataset.id,
                source_id=path.relative_to(source.path).as_posix(),
                file_name=path.name,
                file_path=path,
                file_extension=path.suffix.lower() or NO_EXTENSION,
                file_size=path.lstat().st_size,
            )
