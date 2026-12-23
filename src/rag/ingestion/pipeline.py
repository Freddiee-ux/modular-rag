"""Import local documents and reconcile completed folder inventories."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rag.core.config import DatasetPipelineConfig, validate_dataset_paths
from rag.ingestion.discovery import discover_local_files, source_document
from rag.ingestion.hashing import calculate_file_hash
from rag.ingestion.repository import IngestionRepository
from rag.ingestion.schemas import (
    ChangeType,
    IngestionItemStatus,
    IngestionReport,
    IngestionResult,
    IngestionRunStatus,
)
from rag.ingestion.storage import LocalRawStorage
from rag.ingestion.validation import validate_document
from rag.models import IngestionItem

logger = logging.getLogger(__name__)

_TRY_LOCK = text("SELECT pg_try_advisory_lock(hashtextextended(:dataset_id, 0))")
_UNLOCK = text("SELECT pg_advisory_unlock(hashtextextended(:dataset_id, 0))")
_REGISTRY_LOCK = text("SELECT pg_advisory_xact_lock(17801, 1)")


class IngestionPipeline:
    """Run imports for one dataset using a connection pinned across item transactions."""

    def __init__(self, config: DatasetPipelineConfig, engine: Engine) -> None:
        self.config = config
        self.engine = engine

    def ingest_file(self, dataset_id: str, path: Path) -> IngestionReport:
        """Import a single file without reconciling other source identities."""
        path = Path(os.path.abspath(path))
        if path == self.config.source.path or not path.is_relative_to(self.config.source.path):
            raise ValueError("File must be inside the configured source directory.")
        return self._run(dataset_id, path)

    def sync_folder(self, dataset_id: str) -> IngestionReport:
        """Import all discovered files, then reconcile missing sources in the scanned scope."""
        return self._run(dataset_id, None)

    def _run(self, dataset_id: str, path: Path | None) -> IngestionReport:
        config = self.config
        if dataset_id != config.dataset.id:
            raise ValueError("Dataset ID does not match the ingestion configuration.")
        if not config.ingestion.detect_changes:
            raise ValueError("Versioned ingestion requires detect_changes: true.")
        root = config.source.path
        if root.resolve() != root or config.storage.raw_path.resolve() != config.storage.raw_path:
            raise ValueError("Configured paths changed after configuration was loaded.")
        storage = LocalRawStorage(config.storage.raw_path)

        with (
            self.engine.connect() as connection,
            Session(bind=connection, expire_on_commit=False) as session,
        ):
            parameters = {"dataset_id": dataset_id}
            try:
                acquired = session.scalar(_TRY_LOCK, parameters)
            except SQLAlchemyError:
                connection.invalidate()
                raise
            if not acquired:
                raise ValueError(f"Ingestion is already running for dataset '{dataset_id}'.")
            try:
                return self._ingest_locked(IngestionRepository(session), storage, path)
            finally:
                try:
                    session.rollback()
                    if not connection.invalidated:
                        session.execute(_UNLOCK, parameters)
                        session.rollback()
                except SQLAlchemyError as exc:
                    connection.invalidate()
                    logger.error(
                        "Cannot release writer lock for %s (%s)", dataset_id, type(exc).__name__
                    )

    def _ingest_locked(
        self, repository: IngestionRepository, storage: LocalRawStorage, path: Path | None
    ) -> IngestionReport:
        config = self.config
        session = repository.session
        dataset_id = config.dataset.id
        root = config.source.path
        session.execute(_REGISTRY_LOCK)
        self._check_registered_paths(repository)
        repository.register_dataset(config)
        snapshot = config.model_dump(mode="json")
        snapshot["operation"] = "sync_folder" if path is None else "ingest_file"
        if path is not None:
            snapshot["source_id"] = path.relative_to(root).as_posix()
        run_id = repository.start_ingestion_run(dataset_id, snapshot).run_id
        try:
            session.commit()
            try:
                paths = (
                    list(discover_local_files(root, recursive=config.source.recursive))
                    if path is None
                    else [path]
                )
            except OSError as exc:
                logger.error(
                    "Source inventory failed for dataset %s (%s)", dataset_id, type(exc).__name__
                )
                status = IngestionRunStatus.FAILED
            else:
                seen = {entry.relative_to(root).as_posix() for entry in paths}
                for entry in paths:
                    self._ingest_item(repository, storage, run_id, entry)
                if path is None and config.ingestion.detect_deletions:
                    self._deactivate_missing(repository, run_id, seen)
                report = repository.get_ingestion_report(run_id)
                status = (
                    IngestionRunStatus.COMPLETED_WITH_ERRORS
                    if report.failed
                    else IngestionRunStatus.COMPLETED
                )
            repository.finish_ingestion_run(run_id, status)
            session.commit()
        except Exception:
            try:
                session.rollback()
                if not self._connection_lost(session):
                    report = repository.get_ingestion_report(run_id)
                    if report.status != IngestionRunStatus.RUNNING:
                        return report
                    repository.mark_ingestion_run_failed(run_id)
                    session.commit()
            except (OSError, ValueError, SQLAlchemyError) as exc:
                logger.error("Could not record failed run %s (%s)", run_id, type(exc).__name__)
            raise
        return repository.get_ingestion_report(run_id)

    def _check_registered_paths(self, repository: IngestionRepository) -> None:
        config = self.config
        other_configs = [config]
        for record in repository.list_datasets():
            snapshot = record.configuration
            stored_dataset = snapshot.get("dataset")
            if not isinstance(stored_dataset, dict):
                raise ValueError(
                    f"Registered configuration for '{record.dataset_id}' is incomplete."
                )
            dataset = {key: value for key, value in stored_dataset.items() if key != "adapter"}
            try:
                previous = DatasetPipelineConfig.model_validate({**snapshot, "dataset": dataset})
            except ValueError as exc:
                raise ValueError(
                    f"Registered configuration for '{record.dataset_id}' is invalid."
                ) from exc
            if previous.dataset.id != record.dataset_id:
                raise ValueError("Registered dataset ID does not match its configuration.")
            if record.dataset_id == config.dataset.id:
                for registered, current in (
                    (Path(snapshot["source"]["path"]), config.source.path),
                    (Path(snapshot["storage"]["raw_path"]), config.storage.raw_path),
                ):
                    if registered.is_absolute() and registered != current:
                        raise ValueError(
                            "Registered source and raw storage paths cannot be changed."
                        )
                if (previous.source.path, previous.storage.raw_path) != (
                    config.source.path,
                    config.storage.raw_path,
                ):
                    raise ValueError("Registered source and raw storage paths cannot be changed.")
            else:
                other_configs.append(previous)
        validate_dataset_paths(other_configs)

    def _ingest_item(
        self,
        repository: IngestionRepository,
        storage: LocalRawStorage,
        run_id: UUID,
        path: Path,
    ) -> None:
        config = self.config
        session = repository.session
        dataset_id = config.dataset.id
        source_id = path.relative_to(config.source.path).as_posix()
        candidate_path: Path | None = None
        item_id: UUID | None = None
        stage = "Source validation"
        try:
            source = source_document(dataset_id, config.source.path, path)
            validate_document(source, config.ingestion.allowed_extensions)
            stage = "Source hashing"
            content_hash = calculate_file_hash(source.file_path)
            stage = "Document registration"
            document = repository.find_document(dataset_id, source_id)
            if document is None:
                document = repository.create_document(dataset_id, source_id, source.file_name)
                change = ChangeType.NEW
                version = None
            else:
                change = ChangeType.MODIFIED if document.is_active else ChangeType.REACTIVATED
                version = repository.get_latest_document_version(document.document_id)

            if version is not None and version.content_hash == content_hash:
                stage = "Raw version verification"
                if not storage.verify_stored_hash(version.storage_path, content_hash):
                    raise OSError("Registered raw version failed integrity verification.")
                if change == ChangeType.MODIFIED:
                    change = ChangeType.UNCHANGED
            else:
                stage = "Raw storage"
                number = 1 if version is None else version.version_number + 1
                candidate_path = storage.build_version_path(
                    document.document_id, number, source.file_name
                )
                if candidate_path.exists() and not repository.storage_path_is_referenced(
                    str(candidate_path)
                ):
                    storage.remove_unreferenced_document(candidate_path)
                else:
                    storage.cleanup_incomplete_write(candidate_path)
                copied = storage.save_document(
                    source.file_path,
                    document.document_id,
                    number,
                    source.file_name,
                    expected_hash=content_hash,
                )
                if copied.stat().st_size != source.file_size:
                    raise OSError("Source size changed during ingestion.")
                stage = "Version registration"
                duplicates = repository.find_content_duplicates(
                    dataset_id, document.document_id, content_hash
                )
                metadata = dict(source.metadata)
                if duplicates:
                    metadata["duplicate_source_ids"] = duplicates
                version = repository.create_document_version(
                    document.document_id,
                    number,
                    content_hash,
                    str(copied),
                    source.file_size,
                    source.file_extension,
                    metadata,
                )
            stage = "Item registration"
            if change == ChangeType.REACTIVATED:
                repository.reactivate_document(document.document_id)
            item_id = repository.record_ingestion_item(
                run_id,
                IngestionResult(
                    source_id=source_id,
                    document_id=document.document_id,
                    version_id=version.version_id,
                    change_type=change,
                    status=(
                        IngestionItemStatus.SKIPPED
                        if change == ChangeType.UNCHANGED
                        else IngestionItemStatus.SUCCESS
                    ),
                ),
            ).item_id
            session.commit()
        except (OSError, ValueError, SQLAlchemyError) as exc:
            session.rollback()
            if self._connection_lost(session):
                raise
            if item_id is not None and session.get(IngestionItem, item_id) is not None:
                return
            if candidate_path is not None:
                self._cleanup_failed_copy(repository, storage, candidate_path)
            reason = f"{stage} failed ({type(exc).__name__})."
            if stage == "Source validation" and isinstance(exc, ValueError):
                reason = str(exc)
            repository.record_ingestion_item(
                run_id,
                IngestionResult(
                    source_id=source_id,
                    status=IngestionItemStatus.FAILED,
                    error_message=reason,
                ),
            )
            session.commit()

    @staticmethod
    def _cleanup_failed_copy(
        repository: IngestionRepository, storage: LocalRawStorage, path: Path
    ) -> None:
        if repository.storage_path_is_referenced(str(path)):
            return
        try:
            storage.remove_unreferenced_document(path)
        except (OSError, ValueError) as exc:
            logger.warning("Unregistered raw copy cleanup failed (%s)", type(exc).__name__)

    @staticmethod
    def _connection_lost(session: Session) -> bool:
        bind = session.get_bind()
        return isinstance(bind, Connection) and bind.invalidated

    def _deactivate_missing(
        self, repository: IngestionRepository, run_id: UUID, seen: set[str]
    ) -> None:
        dataset_id = self.config.dataset.id
        missing = [
            document
            for document in repository.list_active_documents(dataset_id)
            if document.source_id not in seen
            and (self.config.source.recursive or "/" not in document.source_id)
        ]
        repository.mark_documents_inactive(dataset_id, [doc.document_id for doc in missing])
        for document in missing:
            version = repository.get_latest_document_version(document.document_id)
            repository.record_ingestion_item(
                run_id,
                IngestionResult(
                    source_id=document.source_id,
                    document_id=document.document_id,
                    version_id=version.version_id if version else None,
                    change_type=ChangeType.DELETED,
                    status=IngestionItemStatus.SUCCESS,
                ),
            )
