"""Unit tests for streaming SHA-256 content hashing."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from rag.ingestion.hashing import calculate_file_hash


def test_calculate_file_hash_matches_stdlib_sha256(tmp_path: Path) -> None:
    payload = b"Modular RAG synthetic content\nLine 2: 0,05 m3/s\x00\xff"
    target = tmp_path / "sample.bin"
    target.write_bytes(payload)

    digest = calculate_file_hash(target)

    expected = hashlib.sha256(payload).hexdigest()
    assert digest == expected
    assert len(digest) == 64
    assert digest == digest.lower()


def test_calculate_file_hash_empty_file(tmp_path: Path) -> None:
    target = tmp_path / "empty.txt"
    target.write_bytes(b"")

    assert calculate_file_hash(target) == hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize("block_size", [1, 7, 64, 4096])
def test_calculate_file_hash_streams_multiple_blocks(tmp_path: Path, block_size: int) -> None:
    payload = bytes(range(256)) * 13
    target = tmp_path / "chunked.bin"
    target.write_bytes(payload)

    digest = calculate_file_hash(target, block_size=block_size)

    assert digest == hashlib.sha256(payload).hexdigest()


def test_calculate_file_hash_respects_block_size_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"abcdefghijklmnopqrstuvwxyz"
    target = tmp_path / "tracked.txt"
    target.write_bytes(payload)

    read_sizes: list[int] = []
    real_open = Path.open

    class _TrackingStream:
        def __init__(self, wrapped: object) -> None:
            self._wrapped = wrapped

        def read(self, size: int = -1) -> bytes:
            read_sizes.append(size)
            return self._wrapped.read(size)  # type: ignore[attr-defined]

        def __enter__(self) -> _TrackingStream:
            return self

        def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
            self._wrapped.close()  # type: ignore[attr-defined]

    def tracking_open(self: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        handle = real_open(self, mode, *args, **kwargs)
        if self == target and mode == "rb":
            return _TrackingStream(handle)
        return handle

    monkeypatch.setattr(Path, "open", tracking_open)

    digest = calculate_file_hash(target, block_size=5)

    assert digest == hashlib.sha256(payload).hexdigest()
    assert read_sizes == [5, 5, 5, 5, 5, 5, 5]


@pytest.mark.parametrize("invalid_block_size", [0, -1, -1024, False, True, "64"])
def test_calculate_file_hash_rejects_invalid_block_size(
    tmp_path: Path, invalid_block_size: object
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"hello")

    with pytest.raises(ValueError, match="block_size must be a positive integer"):
        calculate_file_hash(target, block_size=invalid_block_size)  # type: ignore[arg-type]


def test_calculate_file_hash_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.txt"

    with pytest.raises(FileNotFoundError):
        calculate_file_hash(missing)


def test_calculate_file_hash_rejects_directory(tmp_path: Path) -> None:
    directory = tmp_path / "subdir"
    directory.mkdir()

    with pytest.raises(IsADirectoryError):
        calculate_file_hash(directory)


def test_calculate_file_hash_propagates_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "blocked.txt"
    target.write_bytes(b"secret")

    def deny_open(*args: object, **kwargs: object) -> object:
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "open", deny_open)

    with pytest.raises(PermissionError, match="access denied"):
        calculate_file_hash(target)
