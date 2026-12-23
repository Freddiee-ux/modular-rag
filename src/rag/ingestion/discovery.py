"""Local filesystem discovery for dataset sources."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

from rag.ingestion.schemas import SourceDocument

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


def source_document(dataset_id: str, source_path: Path, path: Path) -> SourceDocument:
    """Construct the same source identity for a single file or a folder scan."""
    root = source_path.resolve()
    path = Path(os.path.abspath(path))
    relative = path.relative_to(root)
    attributes = path.lstat()
    if (
        not stat.S_ISREG(attributes.st_mode)
        or path.name == ".gitkeep"
        or path.resolve(strict=True) != path
    ):
        raise ValueError("Source must be a regular file inside the dataset source path.")
    return SourceDocument(
        dataset_id=dataset_id,
        source_id=relative.as_posix(),
        file_name=path.name,
        file_path=path,
        file_extension=path.suffix.lower() or NO_EXTENSION,
        file_size=attributes.st_size,
    )
