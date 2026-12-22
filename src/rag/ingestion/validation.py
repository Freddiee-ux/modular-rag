"""Source document validation skeleton."""

from __future__ import annotations

from collections.abc import Sequence

from rag.ingestion.schemas import SourceDocument


def validate_document(
    document: SourceDocument,
    allowed_extensions: Sequence[str],
) -> None:
    """Validate a discovered source document before hashing and storage.

    Future implementation responsibilities:
    - Verify the file extension is included in ``allowed_extensions``.
    - Confirm the source file exists and is readable.
    - Reject empty (zero-byte) files.
    - Validate required file metadata invariants.

    Args:
        document: Discovered ``SourceDocument`` contract to validate.
        allowed_extensions: Normalized list of permitted file extensions
            (e.g. ``[".pdf", ".txt"]``).
    """
    raise NotImplementedError("validate_document is not implemented yet.")
