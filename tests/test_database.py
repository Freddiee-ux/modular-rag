"""PostgreSQL integration tests using an isolated disposable test database."""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from rag.core.database import check_database_connection, session_scope
from rag.ingestion.schemas import IngestionItemStatus, IngestionRunStatus
from rag.models import Dataset, Document, DocumentVersion, IngestionItem, IngestionRun

pytestmark = pytest.mark.integration


def test_database_connectivity(migrated_db_engine: Engine) -> None:
    assert check_database_connection(migrated_db_engine) is True


def test_migration_creates_all_five_application_tables(migrated_db_engine: Engine) -> None:
    inspector = inspect(migrated_db_engine)
    table_names = set(inspector.get_table_names())

    expected_tables = {
        "datasets",
        "documents",
        "document_versions",
        "ingestion_runs",
        "ingestion_items",
    }
    assert expected_tables.issubset(table_names)

    version_columns = {col["name"] for col in inspector.get_columns("document_versions")}
    assert "metadata" in version_columns
    assert all(col["name"] != "adapter" for col in inspector.get_columns("datasets"))


def test_migration_downgrade_and_reupgrade(
    alembic_test_config: AlembicConfig,
    migrated_db_engine: Engine,
) -> None:
    command.downgrade(alembic_test_config, "base")
    tables_after_downgrade = set(inspect(migrated_db_engine).get_table_names())
    assert "datasets" not in tables_after_downgrade
    assert "ingestion_items" not in tables_after_downgrade

    command.upgrade(alembic_test_config, "head")
    tables_after_upgrade = set(inspect(migrated_db_engine).get_table_names())
    assert {
        "datasets",
        "documents",
        "document_versions",
        "ingestion_runs",
        "ingestion_items",
    }.issubset(tables_after_upgrade)


def test_adapter_migration_preserves_legacy_dataset_and_run(
    alembic_test_config: AlembicConfig, migrated_db_engine: Engine
) -> None:
    before_removal = "0001_initial_schema"
    snapshot = {"dataset": {"id": "legacy_fixture", "adapter": "legacy"}}
    command.downgrade(alembic_test_config, before_removal)
    try:
        with migrated_db_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO datasets (dataset_id, name, adapter, configuration) VALUES "
                    "('legacy_fixture', 'Legacy', 'legacy', "
                    "jsonb_build_object('dataset', "
                    "jsonb_build_object('id', 'legacy_fixture', 'adapter', 'legacy')))"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO ingestion_runs (run_id, dataset_id, status, config_snapshot) "
                    "SELECT 'e4ff2f57-3bfd-4fac-a25e-16c9b6b361e4', dataset_id, 'COMPLETED', "
                    "configuration FROM datasets WHERE dataset_id = 'legacy_fixture'"
                )
            )

        command.upgrade(alembic_test_config, "head")
        with Session(migrated_db_engine) as session:
            dataset = session.get(Dataset, "legacy_fixture")
            assert dataset is not None
            assert dataset.configuration == snapshot
            assert dataset.ingestion_runs[0].config_snapshot == snapshot
            session.add(Dataset(dataset_id="new_fixture", name="New", configuration={}))
            session.commit()

        command.downgrade(alembic_test_config, before_removal)
        with migrated_db_engine.connect() as connection:
            adapters = dict(
                connection.execute(
                    text(
                        "SELECT dataset_id, adapter FROM datasets "
                        "WHERE dataset_id IN ('legacy_fixture', 'new_fixture')"
                    )
                ).all()
            )
        assert adapters == {"legacy_fixture": "legacy", "new_fixture": "generic"}
    finally:
        command.upgrade(alembic_test_config, "head")
        with migrated_db_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ingestion_runs WHERE dataset_id = 'legacy_fixture'")
            )
            connection.execute(
                text("DELETE FROM datasets WHERE dataset_id IN ('legacy_fixture', 'new_fixture')")
            )


def test_document_identity_uniqueness_per_dataset(db_session: Session) -> None:
    dataset_a = Dataset(
        dataset_id="generic",
        name="General Documents",
        configuration={"source": {"type": "local"}},
    )
    dataset_b = Dataset(
        dataset_id="joss",
        name="JOSS",
        configuration={"source": {"type": "local"}},
    )
    db_session.add_all([dataset_a, dataset_b])
    db_session.flush()

    doc_a = Document(dataset_id="generic", source_id="paper.pdf", file_name="paper.pdf")
    doc_b = Document(dataset_id="joss", source_id="paper.pdf", file_name="paper.pdf")
    db_session.add_all([doc_a, doc_b])
    db_session.commit()

    duplicate = Document(dataset_id="generic", source_id="paper.pdf", file_name="paper.pdf")
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_document_version_uniqueness_and_non_unique_content_hash(db_session: Session) -> None:
    dataset = Dataset(
        dataset_id="generic",
        name="General Documents",
        configuration={},
    )
    db_session.add(dataset)
    db_session.flush()

    doc_1 = Document(dataset_id="generic", source_id="a.txt", file_name="a.txt")
    doc_2 = Document(dataset_id="generic", source_id="b.txt", file_name="b.txt")
    db_session.add_all([doc_1, doc_2])
    db_session.flush()

    shared_hash = "a" * 64
    v1_doc1 = DocumentVersion(
        document_id=doc_1.document_id,
        version_number=1,
        content_hash=shared_hash,
        storage_path="data/raw/generic/doc1/v1/a.txt",
        file_size=128,
        file_type=".txt",
        document_metadata={"lang": "id"},
    )
    v1_doc2 = DocumentVersion(
        document_id=doc_2.document_id,
        version_number=1,
        content_hash=shared_hash,
        storage_path="data/raw/generic/doc2/v1/b.txt",
        file_size=128,
        file_type=".txt",
        document_metadata={"lang": "en"},
    )
    db_session.add_all([v1_doc1, v1_doc2])
    db_session.commit()

    duplicate_version = DocumentVersion(
        document_id=doc_1.document_id,
        version_number=1,
        content_hash="b" * 64,
        storage_path="data/raw/generic/doc1/v1/a_dup.txt",
        file_size=64,
        file_type=".txt",
        document_metadata={},
    )
    db_session.add(duplicate_version)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_foreign_key_constraints_and_nullable_ingestion_item_refs(db_session: Session) -> None:
    orphan_doc = Document(dataset_id="nonexistent", source_id="x.pdf", file_name="x.pdf")
    db_session.add(orphan_doc)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    dataset = Dataset(
        dataset_id="generic",
        name="General Documents",
        configuration={},
    )
    db_session.add(dataset)
    db_session.flush()

    run = IngestionRun(
        dataset_id="generic",
        status=IngestionRunStatus.RUNNING.value,
        config_snapshot={"dataset": {"id": "generic"}},
    )
    db_session.add(run)
    db_session.flush()

    failed_item = IngestionItem(
        run_id=run.run_id,
        document_id=None,
        version_id=None,
        source_id="corrupt.bin",
        change_type=None,
        status=IngestionItemStatus.FAILED.value,
        error_message="Unsupported file type",
    )
    db_session.add(failed_item)
    db_session.commit()

    stored = db_session.get(IngestionItem, failed_item.item_id)
    assert stored is not None
    assert stored.document_id is None
    assert stored.version_id is None


def test_jsonb_storage_round_trip(db_session: Session) -> None:
    nested_config = {
        "dataset": {"id": "joss", "adapter": "joss"},
        "ingestion": {"allowed_extensions": [".pdf", ".txt"], "detect_changes": True},
    }
    dataset = Dataset(
        dataset_id="joss",
        name="JOSS",
        configuration=nested_config,
    )
    db_session.add(dataset)
    db_session.flush()

    doc = Document(dataset_id="joss", source_id="paper.pdf", file_name="paper.pdf")
    db_session.add(doc)
    db_session.flush()

    version = DocumentVersion(
        document_id=doc.document_id,
        version_number=1,
        content_hash="c" * 64,
        storage_path="data/raw/joss/doc/v1/paper.pdf",
        file_size=512,
        file_type=".pdf",
        document_metadata={"tags": ["open-source", "python"], "page_count": 4},
    )
    db_session.add(version)
    db_session.commit()

    db_session.expire_all()
    loaded_dataset = db_session.get(Dataset, "joss")
    loaded_version = db_session.get(DocumentVersion, version.version_id)

    assert loaded_dataset is not None
    assert loaded_dataset.configuration == nested_config
    assert loaded_version is not None
    assert loaded_version.document_metadata == {"tags": ["open-source", "python"], "page_count": 4}


def test_session_scope_rolls_back_on_error(db_session_factory: sessionmaker[Session]) -> None:
    with (
        pytest.raises(RuntimeError, match="forced failure"),
        session_scope(db_session_factory) as session,
    ):
        session.add(
            Dataset(
                dataset_id="rollback_ds",
                name="Rollback Dataset",
                configuration={},
            )
        )
        session.flush()
        raise RuntimeError("forced failure")

    with session_scope(db_session_factory) as session:
        result = session.execute(
            select(Dataset).where(Dataset.dataset_id == "rollback_ds")
        ).scalar_one_or_none()
        assert result is None
