"""Local filesystem discovery skeleton for dataset sources."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path


def discover_local_files(
    source_path: Path,
    *,
    recursive: bool = True,
) -> Iterator[Path]:
    """Discover files under a local source directory.

    Future implementation responsibilities:
    - Support both recursive and non-recursive directory scanning.
    - Yield deterministic, consistently ordered file paths for stable relative ``source_id`` values.
    - Detect missing directories, permission errors, and source access failures explicitly so
      incomplete scans never trigger document deletion.
    - Ignore ``.gitkeep`` placeholder files.

    Args:
        source_path: Root directory containing original dataset source files.
        recursive: Whether to traverse subdirectories recursively.

    Yields:
        Paths to discovered candidate files.
    """
    raise NotImplementedError("discover_local_files is not implemented yet.")
