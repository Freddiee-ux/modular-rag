"""Tests for complete, deterministic local inventories."""

import stat
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from rag.ingestion.discovery import discover_local_files


def test_discovery_skips_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "link.txt").touch()
    monkeypatch.setattr(Path, "lstat", lambda path: SimpleNamespace(st_mode=stat.S_IFLNK))
    assert list(discover_local_files(tmp_path)) == []


def test_discovery_orders_candidates_and_skips_placeholders(tmp_path: Path) -> None:
    nested = tmp_path / "folder"
    nested.mkdir()
    for path in (tmp_path / "z.bin", nested / "README", tmp_path / "folder.txt"):
        path.touch()
    (tmp_path / ".gitkeep").touch()
    (nested / ".gitkeep").touch()

    assert list(discover_local_files(tmp_path, recursive=False)) == [
        tmp_path / "folder.txt",
        tmp_path / "z.bin",
    ]
    assert list(discover_local_files(tmp_path)) == [
        tmp_path / "folder.txt",
        nested / "README",
        tmp_path / "z.bin",
    ]


def test_discovery_distinguishes_empty_missing_and_non_directory(tmp_path: Path) -> None:
    assert list(discover_local_files(tmp_path)) == []
    with pytest.raises(FileNotFoundError):
        list(discover_local_files(tmp_path / "missing"))
    source = tmp_path / "file.txt"
    source.touch()
    with pytest.raises(NotADirectoryError):
        list(discover_local_files(source))


def test_failed_nested_scan_raises_before_any_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "visible.txt").touch()
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    iterdir = Path.iterdir

    def guarded_iterdir(path: Path) -> Iterator[Path]:
        if path == blocked:
            raise PermissionError("blocked directory")
        return iterdir(path)

    monkeypatch.setattr(Path, "iterdir", guarded_iterdir)
    with pytest.raises(PermissionError, match="blocked directory"):
        next(discover_local_files(tmp_path))


def test_discovery_does_not_descend_into_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    junction = tmp_path / "linked"
    junction.mkdir()
    (junction / "outside.txt").touch()
    monkeypatch.setattr(Path, "is_junction", lambda path: path == junction)
    assert list(discover_local_files(tmp_path)) == []
