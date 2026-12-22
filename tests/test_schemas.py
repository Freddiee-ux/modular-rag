"""Unit tests for Pydantic v2 ingestion data contracts and enums."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from rag.ingestion.schemas import (
    ChangeType,
    IngestionItemStatus,
    IngestionReport,
    IngestionResult,
    IngestionRunStatus,
    SourceDocument,
)


def test_valid_source_document_creation_normalizes_extension() -> None:
    doc = SourceDocument(
        dataset_id="joss",
        source_id="2024/paper_001.pdf",
        file_name="paper_001.pdf",
        file_path=Path("data/sources/joss/2024/paper_001.pdf"),
        file_extension="PDF",
        file_size=2048,
    )

    assert doc.dataset_id == "joss"
    assert doc.file_extension == ".pdf"
    assert doc.file_size == 2048
    assert doc.metadata == {}


def test_source_document_rejects_negative_file_size() -> None:
    with pytest.raises(ValidationError):
        SourceDocument(
            dataset_id="generic",
            source_id="doc.txt",
            file_name="doc.txt",
            file_path=Path("data/sources/generic/doc.txt"),
            file_extension=".txt",
            file_size=-1,
        )


def test_source_document_metadata_default_isolation() -> None:
    first = SourceDocument(
        dataset_id="generic",
        source_id="a.txt",
        file_name="a.txt",
        file_path=Path("data/sources/generic/a.txt"),
        file_extension=".txt",
        file_size=10,
    )
    second = SourceDocument(
        dataset_id="generic",
        source_id="b.txt",
        file_name="b.txt",
        file_path=Path("data/sources/generic/b.txt"),
        file_extension=".txt",
        file_size=20,
    )

    first.metadata["author"] = "Ada"
    assert second.metadata == {}


def test_valid_ingestion_status_values() -> None:
    assert [member.value for member in ChangeType] == [
        "NEW",
        "MODIFIED",
        "UNCHANGED",
        "DELETED",
        "REACTIVATED",
    ]
    assert [member.value for member in IngestionRunStatus] == [
        "RUNNING",
        "COMPLETED",
        "COMPLETED_WITH_ERRORS",
        "FAILED",
    ]
    assert [member.value for member in IngestionItemStatus] == [
        "SUCCESS",
        "SKIPPED",
        "FAILED",
    ]

    result = IngestionResult(
        source_id="broken.exe",
        status=IngestionItemStatus.FAILED,
        error_message="Unsupported file extension.",
    )
    assert result.document_id is None
    assert result.version_id is None
    assert result.change_type is None

    report = IngestionReport(
        run_id=uuid.uuid4(),
        dataset_id="generic",
        status=IngestionRunStatus.COMPLETED,
        discovered=5,
        new=3,
        modified=1,
        unchanged=1,
        deleted=2,
        reactivated=0,
        failed=0,
        ready_for_parsing=4,
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    assert report.deleted == 2
    assert report.discovered == 5


def test_invalid_enum_values_are_rejected() -> None:
    with pytest.raises(ValidationError):
        IngestionResult(
            source_id="doc.pdf",
            change_type="CREATED",  # type: ignore[arg-type]
            status=IngestionItemStatus.SUCCESS,
        )

    with pytest.raises(ValidationError):
        IngestionResult(
            source_id="doc.pdf",
            status="UNKNOWN",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        IngestionReport(
            run_id=uuid.uuid4(),
            dataset_id="generic",
            status="DONE",  # type: ignore[arg-type]
            started_at=datetime.now(UTC),
        )


@pytest.mark.parametrize(
    "counter_field",
    [
        "discovered",
        "new",
        "modified",
        "unchanged",
        "deleted",
        "reactivated",
        "failed",
        "ready_for_parsing",
    ],
)
def test_ingestion_report_rejects_negative_counters(counter_field: str) -> None:
    kwargs = {
        "run_id": uuid.uuid4(),
        "dataset_id": "generic",
        "status": IngestionRunStatus.COMPLETED,
        "started_at": datetime.now(UTC),
        counter_field: -1,
    }
    with pytest.raises(ValidationError):
        IngestionReport(**kwargs)  # type: ignore[arg-type]
