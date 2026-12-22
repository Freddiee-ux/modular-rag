"""Streaming file content hashing skeleton."""

from __future__ import annotations

from pathlib import Path


def calculate_file_hash(
    file_path: Path,
    block_size: int = 1024 * 1024,
) -> str:
    """Compute the streaming SHA-256 hex digest of a file.

    Future implementation will stream file contents in ``block_size`` chunks using
    Python's standard ``hashlib`` module to avoid loading large files into memory.

    Args:
        file_path: Path to the file to hash.
        block_size: Chunk size in bytes for streaming reads (default: 1 MiB).

    Returns:
        Lowercase 64-character hexadecimal SHA-256 digest.
    """
    raise NotImplementedError("calculate_file_hash is not implemented yet.")
