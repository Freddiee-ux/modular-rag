"""Integration tests for registry isolation and persisted run reports."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.repository import IngestionRepository
from rag.ingestion.schemas import (
    ChangeType,
    IngestionItemStatus,
    IngestionResult,
    IngestionRunStatus,
)

pytestmark = pytest.mark.integration


def _register_dataset(repo: IngestionRepository, root: Path, dataset_id: str) -> None:
    repo.register_dataset(
        DatasetPipelineConfig.model_validate(
            {
                "dataset": {"id": dataset_id, "name": "Fixture"},
                "source": {"type": "local", "path": root / dataset_id},
                "ingestion": {"allowed_extensions": [".txt"]},
                "storage": {"raw_path": root / "raw" / dataset_id},
            }
        )
    )


def test_registry_preserves_identity_and_scopes_duplicate_candidates(
    db_session: Session, tmp_path: Path
) -> None:
    repo = IngestionRepository(db_session)
    for dataset_id in ("first", "second"):
        _register_dataset(repo, tmp_path, dataset_id)

    first = repo.create_document("first", "a.txt", "a.txt")
    second = repo.create_document("first", "b.txt", "b.txt")
    other_dataset = repo.create_document("second", "a.txt", "a.txt")
    digest = "a" * 64
    for doc in (first, second, other_dataset):
        repo.create_document_version(
            doc.document_id, 1, digest, f"raw/{doc.document_id}", 1, ".txt", {}
        )

    assert repo.find_document("first", "a.txt") == first
    assert repo.find_document("second", "a.txt") == other_dataset
    assert repo.find_content_duplicates("first", first.document_id, digest) == ["b.txt"]

    revised = repo.create_document_version(
        second.document_id, 2, "b" * 64, "raw/revised", 1, ".txt", {}
    )
    assert repo.get_latest_document_version(second.document_id) == revised
    assert repo.get_document_version(revised.version_id) == revised
    assert repo.storage_path_is_referenced("raw/revised")
    assert repo.find_content_duplicates("first", first.document_id, digest) == []

    assert (
        repo.mark_documents_inactive("first", [first.document_id, other_dataset.document_id]) == 1
    )
    assert repo.list_active_documents("first") == [second]
    assert repo.list_active_documents("second") == [other_dataset]
    assert repo.reactivate_document(first.document_id) == first
    assert repo.list_active_documents("first") == [first, second]

    db_session.rollback()
    assert repo.list_datasets() == []


def test_run_report_counts_outcomes_and_rejects_unrelated_item_refs(
    db_session: Session, tmp_path: Path
) -> None:
    repo = IngestionRepository(db_session)
    for dataset_id in ("first", "second"):
        _register_dataset(repo, tmp_path, dataset_id)
    run = repo.start_ingestion_run("first", {"dataset": {"id": "first"}})
    doc = repo.create_document("first", "input.txt", "input.txt")
    version = repo.create_document_version(doc.document_id, 1, "a" * 64, "raw/input", 1, ".txt", {})
    other = repo.create_document("second", "input.txt", "input.txt")

    result = IngestionResult(
        source_id="input.txt",
        document_id=doc.document_id,
        version_id=version.version_id,
        change_type=ChangeType.NEW,
        status=IngestionItemStatus.SUCCESS,
    )
    with pytest.raises(ValueError, match="dataset and source"):
        repo.record_ingestion_item(
            run.run_id, result.model_copy(update={"document_id": other.document_id})
        )
    with pytest.raises(ValueError, match="dataset and source"):
        repo.record_ingestion_item(run.run_id, result.model_copy(update={"source_id": "other.txt"}))
    with pytest.raises(ValueError, match="version does not belong"):
        repo.record_ingestion_item(run.run_id, result.model_copy(update={"document_id": None}))

    repo.record_ingestion_item(run.run_id, result)
    repo.record_ingestion_item(
        run.run_id, IngestionResult(source_id="invalid.bin", status=IngestionItemStatus.FAILED)
    )
    missing = repo.create_document("first", "missing.txt", "missing.txt")
    repo.mark_documents_inactive("first", [missing.document_id])
    repo.record_ingestion_item(
        run.run_id,
        IngestionResult(
            source_id=missing.source_id,
            document_id=missing.document_id,
            status=IngestionItemStatus.SUCCESS,
            change_type=ChangeType.DELETED,
        ),
    )
    repo.finish_ingestion_run(run.run_id, IngestionRunStatus.COMPLETED_WITH_ERRORS)
    report = repo.get_ingestion_report(run.run_id)
    assert (report.discovered, report.new, report.deleted, report.failed) == (2, 1, 1, 1)
    assert report.ready_for_parsing == 1
    assert report.finished_at is not None
    with pytest.raises(ValueError, match="already finished"):
        repo.record_ingestion_item(run.run_id, result)
