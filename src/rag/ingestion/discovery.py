"""Local filesystem discovery for dataset sources."""

from __future__ import annotations

import stat
from collections.abc import Iterator
from pathlib import Path

NO_EXTENSION = ".no-extension"


def discover_local_files(
    source_path: Path,
    *,
    recursive: bool = True,
) -> Iterator[Path]:
    """Yield regular files sorted by their POSIX relative paths after a complete scan.

    Directory and entry lookup errors propagate before any file is yielded.
    Ignore .gitkeep files and skip symlinks and junctions to stay within the source tree.
    """
    directories = [source_path]
    files = []
    while directories:
        for path in directories.pop().iterdir():
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode) and path.name != ".gitkeep":
                files.append(path)
            elif recursive and stat.S_ISDIR(mode) and not path.is_junction():
                directories.append(path)

    yield from sorted(files, key=lambda path: path.relative_to(source_path).as_posix())
