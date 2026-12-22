"""Managed local raw document storage skeleton."""

from __future__ import annotations

import uuid
from pathlib import Path


class LocalRawStorage:
    """Manages immutable versioned raw document copies on the local filesystem.

    Future storage layout convention::

        {raw_path}/{document_id}/v{version_number}/{file_name}

    Existing version directories and files must remain immutable once written.
    """

    def __init__(self, raw_path: Path) -> None:
        self.raw_path = raw_path

    def build_version_path(
        self,
        document_id: uuid.UUID,
        version_number: int,
        file_name: str,
    ) -> Path:
        """Build the deterministic versioned path for a managed raw document copy."""
        raise NotImplementedError("LocalRawStorage.build_version_path is not implemented yet.")

    def save_document(
        self,
        source_path: Path,
        document_id: uuid.UUID,
        version_number: int,
        file_name: str,
        *,
        expected_hash: str | None = None,
    ) -> Path:
        """Copy a raw source file into immutable versioned storage and verify integrity."""
        raise NotImplementedError("LocalRawStorage.save_document is not implemented yet.")

    def get_document_path(self, storage_path: str | Path) -> Path:
        """Resolve and verify an existing managed raw document path for reading."""
        raise NotImplementedError("LocalRawStorage.get_document_path is not implemented yet.")

    def verify_stored_hash(self, storage_path: Path, expected_hash: str) -> bool:
        """Verify that a stored raw file matches its expected SHA-256 content hash."""
        raise NotImplementedError("LocalRawStorage.verify_stored_hash is not implemented yet.")

    def cleanup_incomplete_write(self, target_path: Path) -> None:
        """Remove partial temporary files left behind by a failed write or transaction."""
        raise NotImplementedError(
            "LocalRawStorage.cleanup_incomplete_write is not implemented yet."
        )
