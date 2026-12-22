"""Path-based metadata for the JOSS documentation and ticket export."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import PurePosixPath

from rag.ingestion.adapters.generic import GenericAdapter
from rag.ingestion.schemas import SourceDocument


class JOSSAdapter(GenericAdapter):
    """Enrich recognized export paths without filtering the inventory."""

    def discover(self) -> Iterator[SourceDocument]:
        for document in super().discover():
            path = PurePosixPath(document.source_id)
            match path.parts:
                case (product, "tickets", _) if (
                    path.suffix.lower() == ".md" and path.stem.isdecimal()
                ):
                    document.metadata.update(
                        product=product, document_type="ticket", ticket_code=path.stem
                    )
                case (product, name) if name.lower() == "index.md":
                    document.metadata.update(product=product, document_type="index")
                case (product, _) if path.suffix.lower() == ".docx":
                    document.metadata.update(product=product, document_type="manual")
            yield document
