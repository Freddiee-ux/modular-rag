"""Source document validation."""

from __future__ import annotations

import stat
from collections.abc import Sequence
from pathlib import PurePosixPath

from rag.ingestion.discovery import NO_EXTENSION
from rag.ingestion.schemas import SourceDocument


def validate_document(
    document: SourceDocument,
    allowed_extensions: Sequence[str],
) -> None:
    """Validate metadata, allowed suffix, and accessibility, returning None on success."""
    path = document.file_path
    suffix = path.suffix.lower()
    source_id = PurePosixPath(document.source_id)
    if (
        not document.dataset_id.strip()
        or not source_id.parts
        or source_id.is_absolute()
        or ".." in source_id.parts
        or source_id.as_posix() != document.source_id
        or path.parts[-len(source_id.parts) :] != source_id.parts
        or document.file_name != path.name
        or document.file_extension != (suffix or NO_EXTENSION)
        or document.file_size < 0
    ):
        raise ValueError(f"Invalid file metadata for {document.source_id!r}.")

    if not suffix or not any(
        ext.strip().lower() in (suffix, suffix[1:]) for ext in allowed_extensions
    ):
        raise ValueError(f"Unsupported file extension for {document.source_id!r}: {suffix!r}.")

    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Source is not a regular file: {document.source_id!r}.")
        with path.open("rb") as stream:
            has_content = bool(stream.read(1))
    except OSError as exc:
        raise OSError(f"Unable to read source file {document.source_id!r}: {exc}") from exc

    if not has_content:
        raise ValueError(f"Empty source file: {document.source_id!r}.")
    if document.file_size != info.st_size:
        raise ValueError(f"Invalid file metadata for {document.source_id!r}: file size changed.")
