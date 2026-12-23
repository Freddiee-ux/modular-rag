"""Unit tests for immutable versioned local raw document storage."""

from __future__ import annotations

import hashlib
import os
import subprocess
import uuid
from pathlib import Path

import pytest

from rag.ingestion.storage import LocalRawStorage


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _create_directory_redirect(link_path: Path, target_dir: Path) -> bool:
    """Create a symlink or Windows NTFS junction for containment tests."""
    try:
        link_path.symlink_to(target_dir, target_is_directory=True)
        return True
    except OSError:
        if os.name != "nt":
            return False
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def test_init_validates_raw_path_and_block_size(tmp_path: Path) -> None:
    existing_file = tmp_path / "not_a_dir.txt"
    existing_file.write_bytes(b"x")

    with pytest.raises(ValueError, match="non-empty"):
        LocalRawStorage(Path("   "))

    with pytest.raises(ValueError, match="must be a directory"):
        LocalRawStorage(existing_file)

    for bad_size in (0, -8, True, False):
        with pytest.raises(ValueError, match="block_size"):
            LocalRawStorage(tmp_path / "raw", block_size=bad_size)  # type: ignore[arg-type]


def test_build_version_path_layout_and_leading_space_file_name(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    storage = LocalRawStorage(raw_root)
    doc_id = uuid.uuid4()

    built = storage.build_version_path(doc_id, 2, " leading.txt")

    expected = raw_root.resolve() / str(doc_id) / "v2" / " leading.txt"
    assert built == expected
    assert built.is_absolute()
    assert built.is_relative_to(storage.raw_path)


def test_build_version_path_rejects_invalid_document_id_and_version(tmp_path: Path) -> None:
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    with pytest.raises(ValueError, match="document_id"):
        storage.build_version_path("not-a-uuid", 1, "doc.txt")  # type: ignore[arg-type]

    for bad_version in (0, -1, True, False, "1"):
        with pytest.raises(ValueError, match="version_number"):
            storage.build_version_path(doc_id, bad_version, "doc.txt")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "",
        "   ",
        ".",
        "..",
        "../escape.txt",
        "..\\escape.txt",
        "nested/file.txt",
        "nested\\file.txt",
        "C:drive.txt",
        "doc.txt:stream",
        "bad<name>.txt",
        "bad|name.txt",
        "bad?name.txt",
        "bad*name.txt",
        'bad"name.txt',
        "trailing-dot.txt.",
        "trailing-space.txt ",
        "CON",
        "con.txt",
        "NUL.md",
        "PRN",
        "AUX.pdf",
        "COM1.txt",
        "LPT9.docx",
        "null\x00byte.txt",
        "line\nbreak.txt",
        f".rag-tmp-{'a' * 32}",
    ],
)
def test_build_version_path_rejects_unsafe_file_names(tmp_path: Path, unsafe_name: str) -> None:
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    with pytest.raises(ValueError):
        storage.build_version_path(doc_id, 1, unsafe_name)


def test_save_document_copies_verifies_and_keeps_versions_isolated(tmp_path: Path) -> None:
    source_dir = tmp_path / "sources"
    source_dir.mkdir()
    raw_dir = tmp_path / "raw"
    storage = LocalRawStorage(raw_dir, block_size=11)
    doc_id = uuid.uuid4()

    payload_v1 = b"Synthetic document version 1 with multi-chunk payload."
    source_v1 = source_dir / "guide.txt"
    source_v1.write_bytes(payload_v1)
    hash_v1 = _sha256(payload_v1)

    stored_v1 = storage.save_document(
        source_v1,
        doc_id,
        1,
        "guide.txt",
        expected_hash=hash_v1.upper(),
    )

    assert stored_v1 == storage.build_version_path(doc_id, 1, "guide.txt")
    assert stored_v1.read_bytes() == payload_v1
    assert [entry.name for entry in stored_v1.parent.iterdir()] == ["guide.txt"]
    assert storage.verify_stored_hash(stored_v1, hash_v1) is True
    assert storage.verify_stored_hash(stored_v1, hash_v1.upper()) is True
    assert storage.verify_stored_hash(stored_v1, _sha256(b"other content")) is False

    payload_v2 = b"Synthetic document version 2 with updated bytes."
    source_v1.write_bytes(payload_v2)
    hash_v2 = _sha256(payload_v2)

    stored_v2 = storage.save_document(source_v1, doc_id, 2, "guide.txt", expected_hash=hash_v2)

    assert stored_v2 == storage.build_version_path(doc_id, 2, "guide.txt")
    assert stored_v2.read_bytes() == payload_v2
    assert stored_v1.read_bytes() == payload_v1


def test_save_document_uses_short_staging_name_independent_of_long_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"synthetic content for long filename"
    source = tmp_path / "source.txt"
    source.write_bytes(payload)
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    long_name = f"{'a' * 220}.txt"
    observed_temp_names: list[str] = []
    real_copy = LocalRawStorage._copy_to_temp

    def capture_copy(
        self: LocalRawStorage,
        src: Path,
        temp_path: Path,
        *,
        compute_hash: bool,
    ) -> str | None:
        observed_temp_names.append(temp_path.name)
        assert compute_hash is False
        return real_copy(self, src, temp_path, compute_hash=compute_hash)

    monkeypatch.setattr(LocalRawStorage, "_copy_to_temp", capture_copy)

    # On Windows without long-path support enabled, full path length may exceed 260 chars;
    # test short staging basename independent of the original filename regardless.
    target = storage.build_version_path(doc_id, 1, long_name)
    if os.name == "nt" and len(str(target)) >= 250:
        long_name = f"{'a' * max(64, 240 - len(str(target.parent)) - 5)}.txt"

    stored = storage.save_document(source, doc_id, 1, long_name, expected_hash=_sha256(payload))

    assert stored.name == long_name
    assert stored.read_bytes() == payload
    assert len(observed_temp_names) == 1
    assert observed_temp_names[0].startswith(".rag-tmp-")
    assert len(observed_temp_names[0]) == len(".rag-tmp-") + 32
    assert long_name not in observed_temp_names[0]


def test_save_document_expected_hash_mismatch_cleans_up_without_publishing(
    tmp_path: Path,
) -> None:
    source = tmp_path / "doc.txt"
    source.write_bytes(b"actual synthetic payload")
    raw_dir = tmp_path / "raw"
    storage = LocalRawStorage(raw_dir, block_size=7)
    doc_id = uuid.uuid4()

    wrong_hash = _sha256(b"different payload")
    target = storage.build_version_path(doc_id, 1, "doc.txt")

    with pytest.raises(ValueError, match="hash mismatch"):
        storage.save_document(source, doc_id, 1, "doc.txt", expected_hash=wrong_hash)

    assert not target.exists()
    assert not target.parent.exists()
    assert not (raw_dir / str(doc_id)).exists()


def test_save_document_retry_with_same_bytes_reuses_without_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"immutable synthetic content"
    source = tmp_path / "manual.md"
    source.write_bytes(payload)
    expected_hash = _sha256(payload)

    storage = LocalRawStorage(tmp_path / "raw", block_size=8)
    doc_id = uuid.uuid4()

    first_path = storage.save_document(source, doc_id, 1, "manual.md", expected_hash=expected_hash)
    first_stat = first_path.stat()

    def forbid_link(*args: object, **kwargs: object) -> None:
        raise AssertionError("os.link should not be called when identical target already exists")

    monkeypatch.setattr(os, "link", forbid_link)

    retry_with_hash = storage.save_document(
        source, doc_id, 1, "manual.md", expected_hash=expected_hash
    )
    retry_without_hash = storage.save_document(source, doc_id, 1, "manual.md")

    assert retry_with_hash == first_path
    assert retry_without_hash == first_path
    assert first_path.read_bytes() == payload
    assert first_path.stat().st_ino == first_stat.st_ino
    assert first_path.stat().st_mtime_ns == first_stat.st_mtime_ns
    assert [entry.name for entry in first_path.parent.iterdir()] == ["manual.md"]


def test_save_document_does_not_overwrite_existing_version_with_different_bytes(
    tmp_path: Path,
) -> None:
    original_payload = b"original immutable v1 bytes"
    new_payload = b"conflicting replacement bytes"
    source = tmp_path / "manual.md"
    source.write_bytes(original_payload)

    storage = LocalRawStorage(tmp_path / "raw", block_size=9)
    doc_id = uuid.uuid4()

    stored = storage.save_document(
        source, doc_id, 1, "manual.md", expected_hash=_sha256(original_payload)
    )
    original_stat = stored.stat()

    source.write_bytes(new_payload)
    with pytest.raises(FileExistsError, match="different content"):
        storage.save_document(source, doc_id, 1, "manual.md", expected_hash=_sha256(new_payload))

    with pytest.raises(FileExistsError, match="different content"):
        storage.save_document(source, doc_id, 1, "manual.md")

    with pytest.raises(ValueError, match="hash mismatch"):
        storage.save_document(
            source, doc_id, 1, "manual.md", expected_hash=_sha256(original_payload)
        )

    assert stored.read_bytes() == original_payload
    assert stored.stat().st_ino == original_stat.st_ino
    assert [entry.name for entry in stored.parent.iterdir()] == ["manual.md"]


def test_save_document_handles_concurrent_publish_race_without_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"concurrent synthetic payload"
    source = tmp_path / "race.txt"
    source.write_bytes(payload)
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    def race_same_bytes(src: Path, dst: Path) -> None:
        dst.write_bytes(payload)
        raise FileExistsError(dst)

    monkeypatch.setattr(os, "link", race_same_bytes)
    published = storage.save_document(source, doc_id, 1, "race.txt", expected_hash=_sha256(payload))
    assert published.read_bytes() == payload
    assert [entry.name for entry in published.parent.iterdir()] == ["race.txt"]

    other_payload = b"other writer bytes"

    def race_different_bytes(src: Path, dst: Path) -> None:
        dst.write_bytes(other_payload)
        raise FileExistsError(dst)

    monkeypatch.setattr(os, "link", race_different_bytes)
    target_v2 = storage.build_version_path(doc_id, 2, "race.txt")
    with pytest.raises(FileExistsError, match="different content"):
        storage.save_document(source, doc_id, 2, "race.txt", expected_hash=_sha256(payload))

    assert target_v2.read_bytes() == other_payload
    assert [entry.name for entry in target_v2.parent.iterdir()] == ["race.txt"]


def test_save_document_copy_failure_cleans_up_temp_and_keeps_older_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "notes.txt"
    source.write_bytes(b"version one content")
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    v1_path = storage.save_document(source, doc_id, 1, "notes.txt")

    source.write_bytes(b"version two content that fails mid copy")

    def failing_copy(
        self: LocalRawStorage,
        src: Path,
        temp_path: Path,
        *,
        compute_hash: bool,
    ) -> str | None:
        temp_path.write_bytes(b"partial")
        raise OSError("simulated disk write failure")

    monkeypatch.setattr(LocalRawStorage, "_copy_to_temp", failing_copy)

    v2_target = storage.build_version_path(doc_id, 2, "notes.txt")
    with pytest.raises(OSError, match="simulated disk write failure"):
        storage.save_document(source, doc_id, 2, "notes.txt")

    assert not v2_target.exists()
    assert not v2_target.parent.exists()
    assert v1_path.read_bytes() == b"version one content"


def test_save_document_detects_corrupted_temp_file_without_expected_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"expected clean bytes"
    source = tmp_path / "clean.txt"
    source.write_bytes(payload)
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    real_copy = LocalRawStorage._copy_to_temp

    def corrupting_copy(
        self: LocalRawStorage,
        src: Path,
        temp_path: Path,
        *,
        compute_hash: bool,
    ) -> str | None:
        digest = real_copy(self, src, temp_path, compute_hash=compute_hash)
        temp_path.write_bytes(b"corrupted on disk")
        return digest

    monkeypatch.setattr(LocalRawStorage, "_copy_to_temp", corrupting_copy)

    target = storage.build_version_path(doc_id, 1, "clean.txt")
    with pytest.raises(OSError, match="integrity check failed"):
        storage.save_document(source, doc_id, 1, "clean.txt")

    assert not target.exists()
    assert not target.parent.exists()


def test_save_document_windows_rename_fallback_when_hardlink_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific os.link fallback path")

    payload = b"fallback publish content"
    source = tmp_path / "fallback.txt"
    source.write_bytes(payload)
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    def unsupported_link(src: Path, dst: Path) -> None:
        exc = OSError("Invalid function")
        exc.winerror = 1  # type: ignore[attr-defined]
        raise exc

    monkeypatch.setattr(os, "link", unsupported_link)

    stored = storage.save_document(
        source, doc_id, 1, "fallback.txt", expected_hash=_sha256(payload)
    )
    assert stored.read_bytes() == payload
    assert [entry.name for entry in stored.parent.iterdir()] == ["fallback.txt"]


def test_get_document_path_resolves_absolute_and_relative_managed_paths(tmp_path: Path) -> None:
    source = tmp_path / "sample.txt"
    source.write_bytes(b"hello")
    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()

    stored = storage.save_document(source, doc_id, 1, "sample.txt")
    relative_posix = f"{doc_id}/v1/sample.txt"

    assert storage.get_document_path(stored) == stored
    assert storage.get_document_path(str(stored)) == stored
    assert storage.get_document_path(relative_posix) == stored
    assert storage.verify_stored_hash(relative_posix, _sha256(b"hello")) is True

    with pytest.raises(FileNotFoundError):
        storage.get_document_path(f"{doc_id}/v1/missing.txt")

    with pytest.raises(ValueError, match="managed layout"):
        storage.get_document_path(stored.parent)


@pytest.mark.parametrize(
    "unsafe_storage_path",
    [
        "",
        "   ",
        ".",
        "../outside.txt",
        "..\\outside.txt",
        "nested/../../outside.txt",
        "C:relative.txt",
        "\\Windows\\System32\\cmd.exe",
        "/etc/passwd",
        "\\\\server\\share\\file.txt",
        f"{uuid.uuid4()}/v1/file.txt:ads",
        f"{uuid.uuid4()}/v1/null\x00.txt",
        "arbitrary.txt",
        "not-a-uuid/v1/file.txt",
        f"{uuid.uuid4()}/v0/file.txt",
        f"{uuid.uuid4()}/v1/nested/file.txt",
    ],
)
def test_managed_path_methods_reject_unsafe_or_non_layout_paths(
    tmp_path: Path, unsafe_storage_path: str
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    storage = LocalRawStorage(raw_dir)
    valid_hash = _sha256(b"x")

    with pytest.raises(ValueError):
        storage.get_document_path(unsafe_storage_path)

    with pytest.raises(ValueError):
        storage.verify_stored_hash(unsafe_storage_path, valid_hash)

    with pytest.raises(ValueError):
        storage.cleanup_incomplete_write(unsafe_storage_path)

    with pytest.raises(ValueError):
        storage.remove_unreferenced_document(unsafe_storage_path)


def test_managed_path_methods_reject_root_outside_prefix_sibling_and_external_alias(
    tmp_path: Path,
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_bytes(b"outside")
    prefix_sibling_dir = tmp_path / "raw_evil"
    prefix_sibling_dir.mkdir()
    prefix_sibling_file = prefix_sibling_dir / "file.txt"
    prefix_sibling_file.write_bytes(b"evil")

    storage = LocalRawStorage(raw_dir)
    doc_id = uuid.uuid4()
    source = tmp_path / "doc.txt"
    source.write_bytes(b"real content")
    stored = storage.save_document(source, doc_id, 1, "doc.txt")
    valid_hash = _sha256(b"real content")

    for forbidden in (raw_dir, outside_file, prefix_sibling_file):
        with pytest.raises(ValueError):
            storage.get_document_path(forbidden)
        with pytest.raises(ValueError):
            storage.verify_stored_hash(forbidden, valid_hash)
        with pytest.raises(ValueError):
            storage.cleanup_incomplete_write(forbidden)
        with pytest.raises(ValueError):
            storage.remove_unreferenced_document(forbidden)

    # External alias pointing into raw_dir must be rejected before resolution.
    alias_dir = tmp_path / "external_alias"
    if _create_directory_redirect(alias_dir, raw_dir):
        aliased_file = alias_dir / str(doc_id) / "v1" / stored.name
        assert aliased_file.exists()
        with pytest.raises(ValueError, match="canonical raw root"):
            storage.get_document_path(aliased_file)
        with pytest.raises(ValueError, match="canonical raw root"):
            storage.remove_unreferenced_document(aliased_file)


def test_managed_storage_rejects_internal_symlink_or_junction_escape(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_v1 = outside_dir / "v1"
    outside_v1.mkdir()
    (outside_v1 / "secret.txt").write_bytes(b"outside secret")

    doc_id = uuid.uuid4()
    link_dir = raw_dir / str(doc_id)
    if not _create_directory_redirect(link_dir, outside_dir):
        pytest.skip("Platform did not allow creating a symlink or junction for this test.")

    storage = LocalRawStorage(raw_dir)
    source = tmp_path / "source.txt"
    source.write_bytes(b"new content")

    with pytest.raises(ValueError, match="symlinks or junctions"):
        storage.get_document_path(f"{doc_id}/v1/secret.txt")

    with pytest.raises(ValueError, match="symlinks or junctions"):
        storage.save_document(source, doc_id, 1, "secret.txt")

    with pytest.raises(ValueError, match="symlinks or junctions"):
        storage.cleanup_incomplete_write(f"{doc_id}/v1/secret.txt")

    with pytest.raises(ValueError, match="symlinks or junctions"):
        storage.remove_unreferenced_document(f"{doc_id}/v1/secret.txt")


def test_verify_stored_hash_rejects_malformed_expected_hash(tmp_path: Path) -> None:
    source = tmp_path / "doc.txt"
    source.write_bytes(b"abc")
    storage = LocalRawStorage(tmp_path / "raw")
    stored = storage.save_document(source, uuid.uuid4(), 1, "doc.txt")

    for bad_hash in ("", "abc", "g" * 64, f" {_sha256(b'abc')}", f"{_sha256(b'abc')}\n"):
        with pytest.raises(ValueError, match="64-character hexadecimal"):
            storage.verify_stored_hash(stored, bad_hash)


def test_cleanup_incomplete_write_is_scoped_to_version_dir_and_never_deletes_finalized(
    tmp_path: Path,
) -> None:
    source = tmp_path / "report.pdf"
    payload = b"finalized pdf bytes"
    source.write_bytes(payload)

    storage = LocalRawStorage(tmp_path / "raw")
    doc_id = uuid.uuid4()
    finalized_v1 = storage.save_document(source, doc_id, 1, "report.pdf")

    temp_v1_a = finalized_v1.parent / f".rag-tmp-{'a' * 32}"
    temp_v1_b = finalized_v1.parent / f".rag-tmp-{'b' * 32}"
    temp_v1_a.write_bytes(b"partial a")
    temp_v1_b.write_bytes(b"partial b")

    # Staging file in another version directory must remain untouched.
    v2_dir = storage.raw_path / str(doc_id) / "v2"
    v2_dir.mkdir(parents=True)
    temp_v2 = v2_dir / f".rag-tmp-{'c' * 32}"
    temp_v2.write_bytes(b"partial v2")

    storage.cleanup_incomplete_write(finalized_v1)

    assert finalized_v1.exists()
    assert finalized_v1.read_bytes() == payload
    assert not temp_v1_a.exists()
    assert not temp_v1_b.exists()
    assert temp_v2.exists()

    # Passing a direct staging file path removes it and prunes the now-empty v2 directory.
    storage.cleanup_incomplete_write(temp_v2)

    assert not temp_v2.exists()
    assert not v2_dir.exists()
    assert finalized_v1.exists()

    # Idempotent on non-existent target path.
    storage.cleanup_incomplete_write(storage.build_version_path(doc_id, 3, "report.pdf"))


def test_remove_unreferenced_document_requires_managed_document_layout(tmp_path: Path) -> None:
    source = tmp_path / "doc.txt"
    source.write_bytes(b"unreferenced bytes")
    raw_dir = tmp_path / "raw"
    storage = LocalRawStorage(raw_dir)
    doc_id = uuid.uuid4()

    stored = storage.save_document(source, doc_id, 1, "doc.txt")
    leftover_temp = stored.parent / f".rag-tmp-{'e' * 32}"
    leftover_temp.write_bytes(b"partial")

    # Staging file path is rejected by remove_unreferenced_document (must be document layout).
    with pytest.raises(ValueError, match="staging"):
        storage.remove_unreferenced_document(leftover_temp)

    # Arbitrary non-layout file inside raw_dir is rejected.
    stray_file = raw_dir / "stray.txt"
    stray_file.write_bytes(b"stray")
    with pytest.raises(ValueError, match="managed layout"):
        storage.remove_unreferenced_document(stray_file)
    assert stray_file.exists()

    assert storage.remove_unreferenced_document(stored) is True
    assert not stored.exists()
    assert not leftover_temp.exists()
    assert not (raw_dir / str(doc_id)).exists()
    assert raw_dir.exists()

    assert storage.remove_unreferenced_document(stored) is False
