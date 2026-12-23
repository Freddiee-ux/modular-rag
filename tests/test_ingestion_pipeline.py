"""Isolated PostgreSQL tests for the complete local ingestion workflow."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from rag import cli
from rag.core.config import DatasetPipelineConfig, Settings
from rag.ingestion import pipeline as pipeline_module
from rag.ingestion.pipeline import IngestionPipeline
from rag.ingestion.repository import IngestionRepository
from rag.ingestion.schemas import IngestionResult, IngestionRunStatus
from rag.ingestion.storage import LocalRawStorage
from rag.models import DocumentVersion, IngestionItem

pytestmark = pytest.mark.integration


@pytest.fixture
def ingestion(tmp_path: Path, migrated_db_engine: Engine, db_session: Session) -> IngestionPipeline:
    source = tmp_path / "source"
    source.mkdir()
    config = DatasetPipelineConfig.model_validate(
        {
            "dataset": {"id": "sample", "name": "Sample"},
            "source": {"type": "local", "path": source},
            "storage": {"raw_path": tmp_path / "raw"},
            "ingestion": {"allowed_extensions": [".txt"]},
        }
    )
    return IngestionPipeline(config, migrated_db_engine)


def test_folder_lifecycle_preserves_versions_and_isolates_file_import(
    ingestion: IngestionPipeline, db_session: Session
) -> None:
    root = ingestion.config.source.path
    first = root / "first.txt"
    second = root / "second.txt"
    first.write_bytes(b"initial")
    second.write_bytes(b"initial")

    imported = ingestion.sync_folder("sample")
    assert (imported.discovered, imported.new, imported.ready_for_parsing) == (2, 2, 2)
    repo = IngestionRepository(db_session)
    first_doc = repo.find_document("sample", "first.txt")
    second_doc = repo.find_document("sample", "second.txt")
    assert first_doc is not None and second_doc is not None
    assert first_doc.document_id != second_doc.document_id
    initial = repo.get_latest_document_version(first_doc.document_id)
    duplicate = repo.get_latest_document_version(second_doc.document_id)
    assert initial is not None and duplicate is not None
    assert duplicate.document_metadata["duplicate_source_ids"] == ["first.txt"]
    assert repo.find_content_duplicates("sample", first_doc.document_id, initial.content_hash) == [
        "second.txt"
    ]

    assert ingestion.sync_folder("sample").unchanged == 2
    first.write_bytes(b"updated")
    second.unlink()
    updated = ingestion.ingest_file("sample", first)
    assert (updated.modified, updated.deleted) == (1, 0)
    db_session.refresh(second_doc)
    assert second_doc.is_active
    latest = repo.get_latest_document_version(first_doc.document_id)
    assert latest is not None and latest.version_number == 2
    assert Path(initial.storage_path).read_bytes() == b"initial"
    assert Path(latest.storage_path).read_bytes() == b"updated"

    removed = ingestion.sync_folder("sample")
    assert (removed.discovered, removed.unchanged, removed.deleted) == (1, 1, 1)
    db_session.refresh(second_doc)
    assert not second_doc.is_active
    second.write_bytes(b"initial")
    assert ingestion.sync_folder("sample").reactivated == 1
    db_session.refresh(second_doc)
    assert second_doc.is_active
    assert repo.get_latest_document_version(second_doc.document_id) == duplicate

    second.unlink()
    assert ingestion.sync_folder("sample").deleted == 1
    second.write_bytes(b"new after deletion")
    assert ingestion.sync_folder("sample").reactivated == 1
    assert (
        db_session.scalar(
            select(DocumentVersion.version_number)
            .where(DocumentVersion.document_id == second_doc.document_id)
            .order_by(DocumentVersion.version_number.desc())
            .limit(1)
        )
        == 2
    )


def test_invalid_files_and_failed_scan_do_not_deactivate_sources(
    ingestion: IngestionPipeline, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = ingestion.config.source.path
    existing = root / "existing.txt"
    existing.write_bytes(b"initial")
    ingestion.sync_folder("sample")
    existing.write_bytes(b"")
    (root / "new.txt").write_bytes(b"new")

    report = ingestion.sync_folder("sample")
    assert report.status == IngestionRunStatus.COMPLETED_WITH_ERRORS
    assert (report.discovered, report.new, report.failed, report.deleted) == (2, 1, 1, 0)
    failed_item = db_session.scalars(
        select(IngestionItem).where(
            IngestionItem.run_id == report.run_id, IngestionItem.source_id == "existing.txt"
        )
    ).one()
    assert "Empty source file" in (failed_item.error_message or "")

    def fail_scan(path: Path, *, recursive: bool) -> Iterator[Path]:
        yield path / "new.txt"
        raise PermissionError

    existing.unlink()
    monkeypatch.setattr(pipeline_module, "discover_local_files", fail_scan)
    failed = ingestion.sync_folder("sample")
    assert (failed.status, failed.discovered, failed.deleted) == (IngestionRunStatus.FAILED, 0, 0)
    assert {
        doc.source_id for doc in IngestionRepository(db_session).list_active_documents("sample")
    } == {
        "existing.txt",
        "new.txt",
    }


def test_narrower_scope_and_deletion_setting_preserve_out_of_scope_documents(
    ingestion: IngestionPipeline, db_session: Session
) -> None:
    root = ingestion.config.source.path
    nested = root / "nested"
    nested.mkdir()
    child = nested / "entry.txt"
    child.write_bytes(b"initial")
    ingestion.sync_folder("sample")
    child.unlink()
    ingestion.config.source.recursive = False
    assert ingestion.sync_folder("sample").deleted == 0
    ingestion.config.source.recursive = True
    ingestion.config.ingestion.detect_deletions = False
    assert ingestion.sync_folder("sample").deleted == 0
    assert len(IngestionRepository(db_session).list_active_documents("sample")) == 1
    ingestion.config.ingestion.detect_deletions = True
    assert ingestion.sync_folder("sample").deleted == 1


@pytest.mark.parametrize("commit_reached_server", [False, True])
def test_item_commit_failure_preserves_data_and_retry_is_idempotent(
    ingestion: IngestionPipeline,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    commit_reached_server: bool,
) -> None:
    path = ingestion.config.source.path / "source.txt"
    path.write_bytes(b"initial")
    ingestion.sync_folder("sample")
    path.write_bytes(b"updated")
    record_item = IngestionRepository.record_ingestion_item
    commit = Session.commit
    fail_once = False
    armed = True

    def arm_failure(
        repository: IngestionRepository, run_id: UUID, result: IngestionResult
    ) -> IngestionItem:
        nonlocal fail_once, armed
        item = record_item(repository, run_id, result)
        if armed:
            armed = False
            fail_once = True
        return item

    def fail_commit(session: Session) -> None:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            if commit_reached_server:
                commit(session)
            raise OSError("Synthetic missing commit acknowledgement")
        commit(session)

    monkeypatch.setattr(IngestionRepository, "record_ingestion_item", arm_failure)
    monkeypatch.setattr(Session, "commit", fail_commit)
    attempt = ingestion.sync_folder("sample")
    assert (attempt.failed, attempt.modified) == ((0, 1) if commit_reached_server else (1, 0))
    path_count = sum(item.is_file() for item in ingestion.config.storage.raw_path.rglob("*"))
    assert path_count == (2 if commit_reached_server else 1)
    retry = ingestion.sync_folder("sample")
    assert (retry.unchanged, retry.modified) == ((1, 0) if commit_reached_server else (0, 1))
    versions = db_session.scalars(
        select(DocumentVersion).order_by(DocumentVersion.version_number)
    ).all()
    assert [Path(version.storage_path).read_bytes() for version in versions] == [
        b"initial",
        b"updated",
    ]


@pytest.mark.parametrize("failure", ["hash", "copy"])
def test_storage_and_hash_failure_keep_old_version_active(
    ingestion: IngestionPipeline,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    path = ingestion.config.source.path / "source.txt"
    path.write_bytes(b"initial")
    ingestion.sync_folder("sample")
    path.write_bytes(b"updated")

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("Synthetic input failure")

    with monkeypatch.context() as patched:
        if failure == "hash":
            patched.setattr(pipeline_module, "calculate_file_hash", fail)
        else:
            patched.setattr(LocalRawStorage, "save_document", fail)
        report = ingestion.sync_folder("sample")
        assert (report.failed, report.modified, report.deleted) == (1, 0, 0)
    versions = db_session.scalars(select(DocumentVersion)).all()
    assert len(versions) == 1
    assert Path(versions[0].storage_path).read_bytes() == b"initial"
    assert ingestion.sync_folder("sample").modified == 1


def test_running_writer_serializes_attempts_across_item_commits(
    ingestion: IngestionPipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    (ingestion.config.source.path / "source.txt").write_bytes(b"data")
    other = IngestionPipeline(ingestion.config, ingestion.engine)
    process_item = IngestionPipeline._ingest_item

    def after_commit(self: IngestionPipeline, *args: object) -> None:
        process_item(self, *args)
        with pytest.raises(ValueError, match="already running"):
            other.sync_folder("sample")

    with monkeypatch.context() as patched:
        patched.setattr(IngestionPipeline, "_ingest_item", after_commit)
        assert ingestion.sync_folder("sample").new == 1
    assert other.sync_folder("sample").unchanged == 1


def test_terminal_commit_without_acknowledgement_returns_committed_report(
    ingestion: IngestionPipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    (ingestion.config.source.path / "entry.txt").write_bytes(b"data")
    commit = Session.commit
    calls = 0

    def delayed_acknowledgement(session: Session) -> None:
        nonlocal calls
        calls += 1
        commit(session)
        if calls == 3:
            raise OSError("Synthetic missing run commit acknowledgement")

    monkeypatch.setattr(Session, "commit", delayed_acknowledgement)
    report = ingestion.sync_folder("sample")
    assert (report.status, report.new) == (IngestionRunStatus.COMPLETED, 1)


def test_registry_rejects_cross_dataset_raw_paths_and_registered_root_changes(
    ingestion: IngestionPipeline, tmp_path: Path
) -> None:
    ingestion.sync_folder("sample")
    other = ingestion.config.model_copy(deep=True)
    other.dataset.id = "other"
    other.source.path = tmp_path / "other"
    with pytest.raises(ValueError, match="Dataset paths overlap"):
        IngestionPipeline(other, ingestion.engine).sync_folder("other")
    other.dataset.id = "sample"
    with pytest.raises(ValueError, match="paths cannot be changed"):
        IngestionPipeline(other, ingestion.engine).sync_folder("sample")


def test_file_outside_source_and_disabled_change_detection_are_rejected(
    ingestion: IngestionPipeline, tmp_path: Path, db_session: Session
) -> None:
    with pytest.raises(ValueError, match="inside the configured source"):
        ingestion.ingest_file("sample", tmp_path / "outside.txt")
    ingestion.config.ingestion.detect_changes = False
    with pytest.raises(ValueError, match="requires detect_changes: true"):
        ingestion.sync_folder("sample")
    assert not IngestionRepository(db_session).list_datasets()


def test_cli_imports_file_and_prints_report(
    ingestion: IngestionPipeline, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = ingestion.config.source.path / "first.txt"
    file.write_bytes(b"synthetic")
    config_path = tmp_path / "dataset.yaml"
    config_path.write_text(ingestion.config.model_dump_json(), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: ingestion.engine)
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    result = CliRunner().invoke(
        cli.app, ["ingest", "-c", str(config_path), "--file", str(file.relative_to(tmp_path))]
    )
    assert result.exit_code == 0, result.output
    assert '"new":1' in result.stdout
    assert '"discovered":1' in result.stdout
