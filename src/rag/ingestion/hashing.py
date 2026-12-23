"""Streaming SHA-256 file content hashing."""

from __future__ import annotations

import hashlib
import stat
from pathlib import Path

DEFAULT_HASH_BLOCK_SIZE = 1024 * 1024


def calculate_file_hash(
    file_path: Path,
    block_size: int = DEFAULT_HASH_BLOCK_SIZE,
) -> str:
    """Compute the streaming SHA-256 hex digest of a regular file.

    Streams file contents in ``block_size`` byte chunks using Python's standard
    ``hashlib`` module without loading the entire file into memory.

    Args:
        file_path: Path to the regular file to hash.
        block_size: Positive chunk size in bytes for streaming reads (default: 1 MiB).

    Returns:
        Lowercase 64-character hexadecimal SHA-256 digest.

    Raises:
        ValueError: If ``block_size`` is not a positive integer or ``file_path``
            is not a regular file.
        FileNotFoundError: If ``file_path`` does not exist.
        IsADirectoryError: If ``file_path`` refers to a directory.
        OSError: If the file cannot be stat'd or read.
    """
    if isinstance(block_size, bool) or not isinstance(block_size, int) or block_size <= 0:
        raise ValueError("block_size must be a positive integer.")

    path = Path(file_path)
    file_stat = path.stat()
    if stat.S_ISDIR(file_stat.st_mode):
        raise IsADirectoryError(f"Cannot hash a directory: {path}")
    if not stat.S_ISREG(file_stat.st_mode):
        raise ValueError(f"Expected a regular file for hashing: {path}")

    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(block_size):
            hasher.update(chunk)

    return hasher.hexdigest()
