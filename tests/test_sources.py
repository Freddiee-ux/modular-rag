"""Tests for common local source construction."""

from pathlib import Path

import pytest

from rag.ingestion.discovery import discover_local_files, source_document
from rag.ingestion.schemas import SourceDocument
from rag.ingestion.validation import validate_document


def _validation_outcome(document: SourceDocument) -> str:
    try:
        validate_document(document, [".txt"])
    except ValueError as exc:
        return str(exc)
    return "accepted"


def test_source_identity_for_folder_and_single_file(tmp_path: Path) -> None:
    folder = tmp_path / "source"
    folder.mkdir()
    path = folder / "example.TXT"
    path.write_text("synthetic")
    discovered = [source_document("dataset", folder, item) for item in discover_local_files(folder)]
    assert discovered == [source_document("dataset", folder, path)]
    assert discovered[0].source_id == "example.TXT"
    assert discovered[0].file_extension == ".txt"
    with pytest.raises(ValueError):
        source_document("dataset", folder, tmp_path / "outside.txt")


def test_same_inventory_and_validation_for_two_datasets(tmp_path: Path) -> None:
    records = []
    for dataset_id, folder_name in (("joss", "any"), ("other", "arbitrary")):
        folder = tmp_path / folder_name
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "guide.TXT").write_bytes(b"sample")
        (folder / " leading.txt").write_bytes(b"sample")
        (folder / "unknown.bin").write_bytes(b"sample")
        (folder / "empty.txt").touch()
        (folder / "README").write_bytes(b"sample")
        (folder / ".gitkeep").touch()

        docs = [source_document(dataset_id, folder, path) for path in discover_local_files(folder)]
        assert all(doc.dataset_id == dataset_id and not doc.metadata for doc in docs)
        assert docs[0].file_name == " leading.txt"
        records.append(
            [
                (doc.source_id, doc.file_extension, doc.file_size, _validation_outcome(doc))
                for doc in docs
            ]
        )

    assert records[0] == records[1]
    assert [row[0] for row in records[0]] == [
        " leading.txt",
        "README",
        "empty.txt",
        "nested/guide.TXT",
        "unknown.bin",
    ]
    assert [row[0] for row in records[0] if row[3] == "accepted"] == [
        " leading.txt",
        "nested/guide.TXT",
    ]
