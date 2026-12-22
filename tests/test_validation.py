"""Tests for validation independent of local file discovery."""

from pathlib import Path

import pytest

from rag.ingestion.schemas import IngestionItemStatus, IngestionResult, SourceDocument
from rag.ingestion.validation import validate_document


@pytest.fixture
def document(tmp_path: Path) -> SourceDocument:
    path = tmp_path / "guide.TXT"
    path.write_bytes(b"example")
    return SourceDocument(
        dataset_id="generic",
        source_id="guide.TXT",
        file_name=path.name,
        file_path=path,
        file_extension=".txt",
        file_size=7,
    )


def test_validate_readable_document(document: SourceDocument) -> None:
    assert validate_document(document, [".pdf", ".txt"]) is None
    with pytest.raises(ValueError, match="Unsupported file extension"):
        validate_document(document, [".pdf"])


def test_path_identity_survives_round_trip(tmp_path: Path) -> None:
    path = tmp_path / " leading.txt"
    path.write_bytes(b"x")
    doc = SourceDocument(
        dataset_id="generic",
        source_id=path.name,
        file_name=path.name,
        file_path=path,
        file_extension=".txt",
        file_size=1,
    )
    restored = SourceDocument.model_validate_json(doc.model_dump_json())
    result = IngestionResult(source_id=restored.source_id, status=IngestionItemStatus.SUCCESS)
    assert result.source_id == restored.file_name == path.name
    for allowed in ([".TXT"], ["txt"]):
        validate_document(restored, allowed)


def test_validate_directory_with_allowed_suffix(document: SourceDocument) -> None:
    document.file_path.unlink()
    document.file_path.mkdir()
    with pytest.raises(ValueError, match="not a regular file"):
        validate_document(document, [".txt"])


def test_validate_rejects_extensionless_document_even_with_marker_allowed(tmp_path: Path) -> None:
    path = tmp_path / "README"
    path.write_bytes(b"example")
    document = SourceDocument(
        dataset_id="generic",
        source_id=path.name,
        file_name=path.name,
        file_path=path,
        file_extension=".no-extension",
        file_size=7,
    )
    with pytest.raises(ValueError, match="Unsupported file extension"):
        validate_document(document, [".no-extension"])


def test_validate_empty_document(document: SourceDocument) -> None:
    document.file_path.write_bytes(b"")
    document.file_size = 0
    with pytest.raises(ValueError, match="Empty source file"):
        validate_document(document, [".txt"])


def test_validate_missing_document(document: SourceDocument) -> None:
    document.file_path.unlink()
    with pytest.raises(OSError, match="Unable to read source file"):
        validate_document(document, [".txt"])


def test_validate_unreadable_document(
    document: SourceDocument, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny_open(*args: object, **kwargs: object):
        raise PermissionError("blocked file")

    monkeypatch.setattr(Path, "open", deny_open)
    with pytest.raises(OSError, match="Unable to read source file.*blocked file"):
        validate_document(document, [".txt"])


@pytest.mark.parametrize(
    "updates",
    [
        {"source_id": "../guide.TXT"},
        {"source_id": "/guide.TXT"},
        {"source_id": "nested//guide.TXT"},
        {"source_id": "."},
        {"dataset_id": " "},
        {"source_id": "other/guide.TXT"},
        {"file_name": "wrong.txt"},
        {"file_extension": ".pdf"},
        {"file_size": -1},
        {"file_size": 20},
    ],
)
def test_validate_inconsistent_metadata(
    document: SourceDocument, updates: dict[str, object]
) -> None:
    with pytest.raises(ValueError, match="Invalid file metadata"):
        validate_document(document.model_copy(update=updates), [".txt", ".pdf"])
