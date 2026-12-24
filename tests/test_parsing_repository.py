"""Unit and PostgreSQL integration tests for parsing schema, ORM models, and repository."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, Engine, UniqueConstraint, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, configure_mappers
from sqlalchemy.schema import CreateIndex, CreateTable

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.repository import IngestionRepository
from rag.models import (
    Base,
    DocumentQualityAssessment,
    DocumentQualityAssessmentRecord,
    NormalizedBlock,
    NormalizedBlockRecord,
    ParsedBlock,
    ParsedBlockRecord,
    ParsedDocument,
    ParsedDocumentRecord,
)
from rag.parsing.repository import ParsingRepository
from rag.parsing.schemas import (
    BlockType,
    ParseStatus,
    QualityDecision,
    QualityFinding,
    QualitySeverity,
    SpanMapping,
    VisualLimitation,
    VisualStatus,
)
from rag.parsing.schemas import DocumentQualityAssessment as DocumentQualityAssessmentSchema
from rag.parsing.schemas import NormalizedBlock as NormalizedBlockSchema
from rag.parsing.schemas import ParsedBlock as ParsedBlockSchema
from rag.parsing.schemas import ParsedDocument as ParsedDocumentSchema

PARSER_NAME = "docling"
PARSER_VERSION = "2.159.1"
PARSER_CONFIG_HASH = "a" * 64
NORM_VERSION = "norm-v1"
QUALITY_CONFIG_HASH = "c" * 64
QUALITY_CONFIG_HASH_ALT = "d" * 64
MIGRATION_0003_ID = "0003_parsing_norm_schema"


def _offline_alembic_config(project_root: Path) -> AlembicConfig:
    config = AlembicConfig(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "migrations"))
    config.attributes["database_url"] = "postgresql+psycopg://user:pass@localhost:5432/rag_test"
    return config


def _register_dataset(repo: IngestionRepository, root: Path, dataset_id: str) -> None:
    repo.register_dataset(
        DatasetPipelineConfig.model_validate(
            {
                "dataset": {"id": dataset_id, "name": f"Fixture {dataset_id}"},
                "source": {"type": "local", "path": root / dataset_id},
                "ingestion": {"allowed_extensions": [".txt"]},
                "storage": {"raw_path": root / "raw" / dataset_id},
            }
        )
    )


def _make_parsed_document(
    *,
    version_id: uuid.UUID | None = None,
    parser_config_hash: str = PARSER_CONFIG_HASH,
    status: ParseStatus = ParseStatus.SUCCESS,
    raw_texts: tuple[str, ...] = ("Heading One", "Body paragraph."),
    error_message: str | None = None,
    visual_limitations: list[VisualLimitation] | None = None,
) -> ParsedDocumentSchema:
    blocks = [
        ParsedBlockSchema(
            block_index=index,
            block_type=BlockType.HEADING if index == 0 else BlockType.PARAGRAPH,
            raw_text=text_value,
            page_number=1,
            source_ref=f"page:1#block:{index}",
            visual_status=VisualStatus.NOT_APPLICABLE,
            metadata={"block_order": index},
        )
        for index, text_value in enumerate(raw_texts)
    ]
    return ParsedDocumentSchema(
        version_id=version_id,
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=parser_config_hash,
        detected_format=".txt",
        status=status,
        duration_ms=12,
        blocks=blocks,
        visual_limitations=visual_limitations or [],
        error_message=error_message,
    )


def _make_normalized_blocks(
    parsed: ParsedDocumentSchema,
    *,
    normalization_version: str = NORM_VERSION,
) -> list[NormalizedBlockSchema]:
    return [
        NormalizedBlockSchema(
            block_index=block.block_index,
            block_type=block.block_type,
            page_number=block.page_number,
            source_ref=block.source_ref,
            normalization_version=normalization_version,
            raw_text=block.raw_text,
            normalized_text=block.raw_text,
            span_map=[
                SpanMapping(
                    norm_start=0,
                    norm_end=len(block.raw_text),
                    raw_start=0,
                    raw_end=len(block.raw_text),
                )
            ],
            warnings=[],
            metadata=dict(block.metadata),
        )
        for block in parsed.blocks
    ]


def test_orm_models_register_tables_constraints_and_restrict_fks() -> None:
    configure_mappers()
    assert ParsedDocumentRecord is ParsedDocument
    assert ParsedBlockRecord is ParsedBlock
    assert NormalizedBlockRecord is NormalizedBlock
    assert DocumentQualityAssessmentRecord is DocumentQualityAssessment

    parsing_tables = {
        "parsed_documents",
        "parsed_blocks",
        "normalized_blocks",
        "document_quality_assessments",
    }
    assert parsing_tables.issubset(Base.metadata.tables.keys())

    for table_name in parsing_tables:
        table = Base.metadata.tables[table_name]
        assert table.foreign_keys, f"{table_name} must declare at least one foreign key"
        for fk in table.foreign_keys:
            assert fk.ondelete == "RESTRICT", (
                f"{table_name}.{fk.parent.name} must use ON DELETE RESTRICT"
            )
        for constraint in table.constraints:
            if constraint.name is not None:
                assert len(constraint.name) <= 63, f"Constraint name too long: {constraint.name}"
        for index in table.indexes:
            assert index.name is not None
            assert len(index.name) <= 63, f"Index name too long: {index.name}"

    parsed_docs = Base.metadata.tables["parsed_documents"]
    parsed_doc_indexes = {idx.name: idx for idx in parsed_docs.indexes}
    current_profile = parsed_doc_indexes["uq_parsed_documents_current_profile"]
    assert current_profile.unique
    assert tuple(col.name for col in current_profile.columns) == (
        "version_id",
        "parser_name",
        "parser_version",
        "parser_config_hash",
    )
    parsed_doc_checks = {c.name for c in parsed_docs.constraints if isinstance(c, CheckConstraint)}
    assert "ck_parsed_documents_duration_ms_non_negative" in parsed_doc_checks
    assert "WHERE is_current = true" in str(
        CreateIndex(current_profile).compile(dialect=postgresql.dialect())
    )
    assert {
        "ix_parsed_documents_version_id",
        "ix_parsed_documents_status",
    } <= parsed_doc_indexes.keys()

    parsed_blocks = Base.metadata.tables["parsed_blocks"]
    assert "metadata" in parsed_blocks.c
    assert ParsedBlock.block_metadata.property.columns[0].name == "metadata"
    parsed_block_uqs = {
        c.name: tuple(col.name for col in c.columns)
        for c in parsed_blocks.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert parsed_block_uqs["uq_parsed_blocks_doc_index"] == (
        "parsed_document_id",
        "block_index",
    )
    parsed_block_checks = {
        c.name for c in parsed_blocks.constraints if isinstance(c, CheckConstraint)
    }
    assert {
        "ck_parsed_blocks_block_index_non_negative",
        "ck_parsed_blocks_page_number_positive",
    }.issubset(parsed_block_checks)

    normalized_blocks = Base.metadata.tables["normalized_blocks"]
    normalized_uqs = {
        c.name: tuple(col.name for col in c.columns)
        for c in normalized_blocks.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert normalized_uqs["uq_normalized_blocks_block_norm_version"] == (
        "parsed_block_id",
        "normalization_version",
    )
    assert {idx.name for idx in normalized_blocks.indexes} == {
        "ix_normalized_blocks_norm_version",
    }

    assessments = Base.metadata.tables["document_quality_assessments"]
    assert "quality_config_hash" in assessments.c
    assert assessments.c["quality_config_hash"].nullable is False
    assessment_indexes = {idx.name: idx for idx in assessments.indexes}
    assert set(assessment_indexes.keys()) == {
        "ix_quality_assessments_parsed_doc_norm_current",
        "uq_quality_assessments_parsed_doc_norm_current",
    }
    partial_unique = assessment_indexes["uq_quality_assessments_parsed_doc_norm_current"]
    assert partial_unique.unique is True

    dialect = postgresql.dialect()
    for table_name in parsing_tables:
        ddl = str(CreateTable(Base.metadata.tables[table_name]).compile(dialect=dialect))
        assert "ON DELETE RESTRICT" in ddl
    partial_ddl = str(CreateIndex(partial_unique).compile(dialect=dialect))
    assert "CREATE UNIQUE INDEX uq_quality_assessments_parsed_doc_norm_current" in partial_ddl
    assert "WHERE is_current = true" in partial_ddl


def test_alembic_migration_0003_chain_and_offline_sql(
    project_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _offline_alembic_config(project_root)
    script = ScriptDirectory.from_config(config)

    assert script.get_revision("0004_chunking_schema").down_revision == MIGRATION_0003_ID
    rev = script.get_revision(MIGRATION_0003_ID)
    assert rev is not None
    assert len(rev.revision) <= 32
    assert rev.down_revision == "0002_remove_dataset_adapter"
    assert callable(getattr(rev.module, "upgrade", None))
    assert callable(getattr(rev.module, "downgrade", None))

    command.upgrade(
        config,
        f"0002_remove_dataset_adapter:{MIGRATION_0003_ID}",
        sql=True,
    )
    upgrade_sql = capsys.readouterr().out
    for table_name in (
        "parsed_documents",
        "parsed_blocks",
        "normalized_blocks",
        "document_quality_assessments",
    ):
        assert f"CREATE TABLE {table_name}" in upgrade_sql
    assert "quality_config_hash VARCHAR(64) NOT NULL" in upgrade_sql
    assert "CONSTRAINT ck_parsed_documents_duration_ms_non_negative CHECK" in upgrade_sql
    assert "CONSTRAINT ck_parsed_blocks_block_index_non_negative CHECK" in upgrade_sql
    assert "CONSTRAINT ck_parsed_blocks_page_number_positive CHECK" in upgrade_sql
    assert "ON DELETE RESTRICT" in upgrade_sql
    assert "CREATE UNIQUE INDEX uq_quality_assessments_parsed_doc_norm_current" in upgrade_sql
    assert "WHERE is_current = true" in upgrade_sql

    command.downgrade(
        config,
        f"{MIGRATION_0003_ID}:0002_remove_dataset_adapter",
        sql=True,
    )
    downgrade_sql = capsys.readouterr().out
    drop_positions = [
        downgrade_sql.index(f"DROP TABLE {table_name}")
        for table_name in (
            "document_quality_assessments",
            "normalized_blocks",
            "parsed_blocks",
            "parsed_documents",
        )
    ]
    assert drop_positions == sorted(drop_positions)


class _StubScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def __iter__(self) -> Any:
        return iter(self._rows)

    def one_or_none(self) -> Any:
        if not self._rows:
            return None
        assert len(self._rows) == 1
        return self._rows[0]


class _StubExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _UnitRepoSession:
    """Minimal in-memory SQLAlchemy Session double for unit testing repository invariants."""

    def __init__(self) -> None:
        self.parsed_docs: dict[uuid.UUID, ParsedDocumentRecord] = {}
        self.parsed_blocks: list[ParsedBlockRecord] = []
        self.assessments: dict[uuid.UUID, DocumentQualityAssessmentRecord] = {}
        self.added: list[Any] = []
        self.statements: list[str] = []
        self.scalar_value: Any = 0

    def _compile(self, stmt: Any) -> tuple[str, dict[str, Any]]:
        compiled = stmt.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.statements.append(sql)
        return sql, dict(compiled.params)

    def get(self, model: type[Any], ident: uuid.UUID) -> Any:
        if model is ParsedDocumentRecord:
            return self.parsed_docs.get(ident)
        if model is DocumentQualityAssessmentRecord:
            return self.assessments.get(ident)
        raise AssertionError(f"Unexpected get({model}, {ident})")

    def scalar(self, stmt: Any) -> Any:
        self._compile(stmt)
        return self.scalar_value

    def scalars(self, stmt: Any) -> _StubScalarResult:
        sql, params = self._compile(stmt)
        if "FROM parsed_blocks" in sql:
            return _StubScalarResult(list(self.parsed_blocks))
        if "FROM document_quality_assessments" in sql:
            rows = [
                row
                for row in self.assessments.values()
                if (
                    "parsed_document_id_1" not in params
                    or row.parsed_document_id == params["parsed_document_id_1"]
                )
                and (
                    "normalization_version_1" not in params
                    or row.normalization_version == params["normalization_version_1"]
                )
            ]
            if "is_current IS true" in sql:
                rows = [row for row in rows if row.is_current]
            return _StubScalarResult(rows)
        raise AssertionError(f"Unexpected scalars SQL: {sql}")

    def execute(self, stmt: Any) -> _StubExecuteResult:
        self._compile(stmt)
        return _StubExecuteResult([])

    def add(self, obj: Any) -> None:
        if isinstance(obj, DocumentQualityAssessmentRecord):
            if obj.assessment_id is None:
                obj.assessment_id = uuid.uuid4()
            if obj.created_at is None:
                obj.created_at = datetime.now(UTC)
            self.assessments[obj.assessment_id] = obj
        self.added.append(obj)

    def flush(self) -> None:
        return None


def test_count_parsed_blocks_uses_sql_count_without_loading_raw_text() -> None:
    session = _UnitRepoSession()
    session.scalar_value = 3
    repo = ParsingRepository(session)  # type: ignore[arg-type]

    assert repo.count_parsed_blocks(uuid.uuid4()) == 3
    assert "count(parsed_blocks.parsed_block_id)" in session.statements[-1]
    assert "raw_text" not in session.statements[-1]

    session.scalar_value = None
    assert repo.count_parsed_blocks(uuid.uuid4()) == 0


def test_save_normalized_blocks_rejects_mismatched_raw_text() -> None:
    parsed_doc_id = uuid.uuid4()
    session = _UnitRepoSession()
    session.parsed_docs[parsed_doc_id] = ParsedDocumentRecord(
        parsed_document_id=parsed_doc_id,
        version_id=uuid.uuid4(),
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        status=ParseStatus.SUCCESS.value,
        duration_ms=1,
    )
    session.parsed_blocks = [
        ParsedBlockRecord(
            parsed_block_id=uuid.uuid4(),
            parsed_document_id=parsed_doc_id,
            block_index=0,
            block_type=BlockType.HEADING.value,
            page_number=1,
            source_ref="page:1#block:0",
            visual_status=VisualStatus.NOT_APPLICABLE.value,
            raw_text="Heading One",
            block_metadata={},
        ),
        ParsedBlockRecord(
            parsed_block_id=uuid.uuid4(),
            parsed_document_id=parsed_doc_id,
            block_index=1,
            block_type=BlockType.PARAGRAPH.value,
            page_number=1,
            source_ref="page:1#block:1",
            visual_status=VisualStatus.NOT_APPLICABLE.value,
            raw_text="Body paragraph.",
            block_metadata={},
        ),
    ]
    parsed = _make_parsed_document()
    normalized = _make_normalized_blocks(parsed)
    tampered = NormalizedBlockSchema(
        block_index=1,
        block_type=BlockType.PARAGRAPH,
        page_number=1,
        source_ref="page:1#block:1",
        normalization_version=NORM_VERSION,
        raw_text="Tampered body.",
        normalized_text="Tampered body.",
        span_map=[SpanMapping(norm_start=0, norm_end=14, raw_start=0, raw_end=14)],
    )

    repo = ParsingRepository(session)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="raw_text"):
        repo.save_normalized_blocks(parsed_doc_id, [normalized[0], tampered])
    assert session.added == []


def test_save_quality_assessment_validates_hash_parent_version_current_and_reason() -> None:
    parsed_doc_id = uuid.uuid4()
    session = _UnitRepoSession()
    session.parsed_docs[parsed_doc_id] = ParsedDocumentRecord(
        parsed_document_id=parsed_doc_id,
        version_id=uuid.uuid4(),
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        status=ParseStatus.SUCCESS.value,
        duration_ms=1,
    )
    repo = ParsingRepository(session)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="quality_config_hash"):
        repo.save_quality_assessment(
            parsed_doc_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.PASS,
                normalization_version=NORM_VERSION,
                quality_config_hash=None,
            ),
        )

    first = repo.save_quality_assessment(
        parsed_doc_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.REVIEW,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
        ),
    )
    assert first.quality_config_hash == QUALITY_CONFIG_HASH
    assert first.is_current is True

    with pytest.raises(ValueError, match="parent_assessment_id"):
        repo.save_quality_assessment(
            parsed_doc_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.PASS,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
                review_reason="Missing parent link",
            ),
        )

    with pytest.raises(ValueError, match="review_reason"):
        repo.save_quality_assessment(
            parsed_doc_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.PASS,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
                parent_assessment_id=first.assessment_id,
                review_reason="   ",
            ),
        )

    other_version_parent = DocumentQualityAssessmentRecord(
        assessment_id=uuid.uuid4(),
        parsed_document_id=parsed_doc_id,
        normalization_version="norm-v2",
        quality_config_hash=QUALITY_CONFIG_HASH,
        decision=QualityDecision.PASS.value,
        findings=[],
        review_reason=None,
        parent_assessment_id=None,
        is_current=True,
        created_at=datetime.now(UTC),
    )
    session.assessments[other_version_parent.assessment_id] = other_version_parent
    with pytest.raises(ValueError, match="parent_assessment_id"):
        repo.save_quality_assessment(
            parsed_doc_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.PASS,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
                parent_assessment_id=other_version_parent.assessment_id,
                review_reason="Cross-version parent must fail",
            ),
        )
    del session.assessments[other_version_parent.assessment_id]

    second = repo.save_quality_assessment(
        parsed_doc_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.PASS,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH_ALT,
            parent_assessment_id=first.assessment_id,
            review_reason="Approved after review",
        ),
    )
    assert first.is_current is False
    assert second.is_current is True
    assert second.quality_config_hash == QUALITY_CONFIG_HASH_ALT

    with pytest.raises(ValueError, match="parent_assessment_id"):
        repo.save_quality_assessment(
            parsed_doc_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.REVIEW,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
                parent_assessment_id=first.assessment_id,
                review_reason="Cannot fork from non-current parent",
            ),
        )


def test_list_assessment_history_walks_parent_chain_on_same_clock_tick() -> None:
    parsed_doc_id = uuid.uuid4()
    same_ts = datetime(2026, 12, 24, 0, 0, 0, tzinfo=UTC)
    root_id = uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
    middle_id = uuid.UUID("00000000-0000-4000-8000-000000000001")
    current_id = uuid.UUID("77777777-7777-4777-8777-777777777777")

    root = DocumentQualityAssessmentRecord(
        assessment_id=root_id,
        parsed_document_id=parsed_doc_id,
        normalization_version=NORM_VERSION,
        quality_config_hash=QUALITY_CONFIG_HASH,
        decision=QualityDecision.REVIEW.value,
        findings=[],
        review_reason=None,
        parent_assessment_id=None,
        is_current=False,
        created_at=same_ts,
    )
    middle = DocumentQualityAssessmentRecord(
        assessment_id=middle_id,
        parsed_document_id=parsed_doc_id,
        normalization_version=NORM_VERSION,
        quality_config_hash=QUALITY_CONFIG_HASH,
        decision=QualityDecision.REVIEW.value,
        findings=[],
        review_reason="Rechecked",
        parent_assessment_id=root_id,
        is_current=False,
        created_at=same_ts,
    )
    current = DocumentQualityAssessmentRecord(
        assessment_id=current_id,
        parsed_document_id=parsed_doc_id,
        normalization_version=NORM_VERSION,
        quality_config_hash=QUALITY_CONFIG_HASH,
        decision=QualityDecision.PASS.value,
        findings=[],
        review_reason="Approved",
        parent_assessment_id=middle_id,
        is_current=True,
        created_at=same_ts,
    )

    session = _UnitRepoSession()
    session.assessments = {current_id: current, root_id: root, middle_id: middle}
    repo = ParsingRepository(session)  # type: ignore[arg-type]

    history = repo.list_assessment_history(parsed_doc_id, NORM_VERSION)
    assert [row.assessment_id for row in history] == [root_id, middle_id, current_id]


def test_list_passed_versions_applies_optional_quality_config_hash_filter() -> None:
    session = _UnitRepoSession()
    repo = ParsingRepository(session)  # type: ignore[arg-type]

    repo.list_passed_versions(
        "alpha",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
    )
    assert "quality_config_hash" not in session.statements[-1]

    repo.list_passed_versions(
        "alpha",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
        quality_config_hash=QUALITY_CONFIG_HASH,
    )
    assert "document_quality_assessments.quality_config_hash" in session.statements[-1]


@pytest.mark.integration
def test_migration_0003_downgrade_to_0002_and_reupgrade(
    alembic_test_config: AlembicConfig,
    migrated_db_engine: Engine,
) -> None:
    parsing_tables = {
        "parsed_documents",
        "parsed_blocks",
        "normalized_blocks",
        "document_quality_assessments",
    }

    command.downgrade(alembic_test_config, "0002_remove_dataset_adapter")
    try:
        tables_at_0002 = set(inspect(migrated_db_engine).get_table_names())
        assert parsing_tables.isdisjoint(tables_at_0002)
        assert "document_versions" in tables_at_0002
    finally:
        command.upgrade(alembic_test_config, "head")

    inspector = inspect(migrated_db_engine)
    tables_at_head = set(inspector.get_table_names())
    assert parsing_tables.issubset(tables_at_head)
    parsed_block_columns = {col["name"] for col in inspector.get_columns("parsed_blocks")}
    assert "metadata" in parsed_block_columns


@pytest.mark.integration
def test_parsing_repository_full_round_trip_and_alignment_checks(
    db_session: Session,
    tmp_path: Path,
) -> None:
    ingestion_repo = IngestionRepository(db_session)
    parsing_repo = ParsingRepository(db_session)

    for dataset_id in ("alpha", "beta"):
        _register_dataset(ingestion_repo, tmp_path, dataset_id)

    doc_a = ingestion_repo.create_document("alpha", "a.txt", "a.txt")
    v1 = ingestion_repo.create_document_version(
        doc_a.document_id, 1, "1" * 64, "raw/alpha/a/v1.txt", 10, ".txt", {}
    )
    v2 = ingestion_repo.create_document_version(
        doc_a.document_id, 2, "2" * 64, "raw/alpha/a/v2.txt", 12, ".txt", {}
    )
    doc_inactive = ingestion_repo.create_document("alpha", "inactive.txt", "inactive.txt")
    v_inactive = ingestion_repo.create_document_version(
        doc_inactive.document_id, 1, "3" * 64, "raw/alpha/inactive/v1.txt", 8, ".txt", {}
    )
    ingestion_repo.mark_documents_inactive("alpha", [doc_inactive.document_id])

    doc_beta = ingestion_repo.create_document("beta", "b.txt", "b.txt")
    v_beta = ingestion_repo.create_document_version(
        doc_beta.document_id, 1, "4" * 64, "raw/beta/b/v1.txt", 9, ".txt", {}
    )

    assert parsing_repo.list_active_latest_versions("alpha") == [(doc_a, v2)]
    assert parsing_repo.list_active_latest_versions("alpha", version_id=v2.version_id) == [
        (doc_a, v2)
    ]
    assert parsing_repo.list_active_latest_versions("alpha", version_id=v1.version_id) == [
        (doc_a, v1)
    ]

    with pytest.raises(ValueError, match="does not belong"):
        parsing_repo.list_active_latest_versions("alpha", version_id=v_beta.version_id)
    with pytest.raises(ValueError, match="does not belong"):
        parsing_repo.list_active_latest_versions("alpha", version_id=v_inactive.version_id)
    with pytest.raises(ValueError, match="does not belong"):
        parsing_repo.list_active_latest_versions("alpha", version_id=uuid.uuid4())

    mismatched = _make_parsed_document(version_id=v1.version_id)
    with pytest.raises(ValueError, match="does not match"):
        parsing_repo.save_parsed_document(v2.version_id, mismatched)

    parsed_payload = _make_parsed_document(
        version_id=v2.version_id,
        raw_texts=("Title", "First paragraph", "Second paragraph"),
        visual_limitations=[
            VisualLimitation(
                block_index=2,
                source_ref="page:1#block:2",
                page_number=1,
                reason="ocr_disabled",
            )
        ],
    )
    saved_parsed = parsing_repo.save_parsed_document(v2.version_id, parsed_payload)

    found_parsed = parsing_repo.get_parsed_document(
        v2.version_id,
        PARSER_NAME,
        PARSER_VERSION,
        PARSER_CONFIG_HASH,
    )
    assert found_parsed is not None
    assert found_parsed.parsed_document_id == saved_parsed.parsed_document_id
    assert len(found_parsed.visual_limitations) == 1
    assert found_parsed.visual_limitations[0]["reason"] == "ocr_disabled"

    stored_blocks = parsing_repo.get_parsed_blocks(saved_parsed.parsed_document_id)
    assert parsing_repo.count_parsed_blocks(saved_parsed.parsed_document_id) == 3
    assert [block.block_index for block in stored_blocks] == [0, 1, 2]
    assert [block.raw_text for block in stored_blocks] == [
        "Title",
        "First paragraph",
        "Second paragraph",
    ]
    assert stored_blocks[0].block_metadata == {"block_order": 0}

    assert (
        parsing_repo.has_normalized_blocks(saved_parsed.parsed_document_id, NORM_VERSION) is False
    )

    normalized_payload = _make_normalized_blocks(parsed_payload)
    with pytest.raises(ValueError, match="count"):
        parsing_repo.save_normalized_blocks(saved_parsed.parsed_document_id, normalized_payload[:2])
    with pytest.raises(ValueError, match="Duplicate"):
        parsing_repo.save_normalized_blocks(
            saved_parsed.parsed_document_id,
            [normalized_payload[0], normalized_payload[0], normalized_payload[2]],
        )
    with pytest.raises(ValueError, match="does not exist"):
        parsing_repo.save_normalized_blocks(
            saved_parsed.parsed_document_id,
            [
                normalized_payload[0],
                normalized_payload[1],
                normalized_payload[2].model_copy(update={"block_index": 99}),
            ],
        )
    with pytest.raises(ValueError, match="share one normalization_version"):
        parsing_repo.save_normalized_blocks(
            saved_parsed.parsed_document_id,
            [
                normalized_payload[0],
                normalized_payload[1],
                normalized_payload[2].model_copy(update={"normalization_version": "norm-v2"}),
            ],
        )
    with pytest.raises(ValueError, match="raw_text"):
        parsing_repo.save_normalized_blocks(
            saved_parsed.parsed_document_id,
            [
                normalized_payload[0],
                normalized_payload[1],
                NormalizedBlockSchema(
                    block_index=2,
                    block_type=BlockType.PARAGRAPH,
                    page_number=1,
                    source_ref="page:1#block:2",
                    normalization_version=NORM_VERSION,
                    raw_text="Wrong text",
                    normalized_text="Wrong text",
                    span_map=[SpanMapping(norm_start=0, norm_end=10, raw_start=0, raw_end=10)],
                ),
            ],
        )

    saved_norm = parsing_repo.save_normalized_blocks(
        saved_parsed.parsed_document_id,
        list(reversed(normalized_payload)),
    )
    assert len(saved_norm) == 3
    assert parsing_repo.has_normalized_blocks(saved_parsed.parsed_document_id, NORM_VERSION) is True
    assert parsing_repo.has_normalized_blocks(saved_parsed.parsed_document_id, "norm-v2") is False

    loaded_norm = parsing_repo.get_normalized_blocks(
        saved_parsed.parsed_document_id,
        NORM_VERSION,
    )
    assert [block.normalized_text for block in loaded_norm] == [
        "Title",
        "First paragraph",
        "Second paragraph",
    ]
    assert loaded_norm[0].span_map == [
        {"norm_start": 0, "norm_end": 5, "raw_start": 0, "raw_end": 5}
    ]

    assessment = parsing_repo.save_quality_assessment(
        saved_parsed.parsed_document_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.PASS,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
            findings=[
                QualityFinding(
                    check_name="empty_text",
                    severity=QualitySeverity.INFO,
                    message="All blocks contain extractable text.",
                )
            ],
        ),
    )
    current = parsing_repo.get_current_assessment(saved_parsed.parsed_document_id, NORM_VERSION)
    assert current is not None
    assert current.assessment_id == assessment.assessment_id
    assert current.quality_config_hash == QUALITY_CONFIG_HASH
    assert current.decision == QualityDecision.PASS.value
    assert current.is_current is True
    db_session.commit()


@pytest.mark.integration
def test_list_passed_versions_enforces_strict_filtering_and_dataset_isolation(
    db_session: Session,
    tmp_path: Path,
) -> None:
    ingestion_repo = IngestionRepository(db_session)
    parsing_repo = ParsingRepository(db_session)

    for dataset_id in ("dataset_a", "dataset_b"):
        _register_dataset(ingestion_repo, tmp_path, dataset_id)

    decisions = [
        *[QualityDecision.PASS] * 7,
        *[QualityDecision.REVIEW] * 2,
        QualityDecision.FAILED,
    ]
    passed_docs = []
    for idx, decision in enumerate(decisions):
        doc = ingestion_repo.create_document(
            "dataset_a", f"doc_{idx:02d}.txt", f"doc_{idx:02d}.txt"
        )
        version = ingestion_repo.create_document_version(
            doc.document_id, 1, f"{idx:064x}", f"raw/a/{idx}.txt", 10, ".txt", {}
        )
        parsed_schema = (
            _make_parsed_document(
                version_id=version.version_id,
                status=ParseStatus.FAILED,
                raw_texts=(),
                error_message="Corrupt source file",
            )
            if decision == QualityDecision.FAILED
            else _make_parsed_document(version_id=version.version_id)
        )
        parsed_record = parsing_repo.save_parsed_document(version.version_id, parsed_schema)
        if parsed_schema.blocks:
            parsing_repo.save_normalized_blocks(
                parsed_record.parsed_document_id,
                _make_normalized_blocks(parsed_schema),
            )
        parsing_repo.save_quality_assessment(
            parsed_record.parsed_document_id,
            DocumentQualityAssessmentSchema(
                decision=decision,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
            ),
        )
        if decision == QualityDecision.PASS:
            passed_docs.append(doc)

    other_doc = ingestion_repo.create_document("dataset_b", "doc_00.txt", "doc_00.txt")
    other_version = ingestion_repo.create_document_version(
        other_doc.document_id, 1, "f" * 64, "raw/b/0.txt", 10, ".txt", {}
    )
    other_parsed = parsing_repo.save_parsed_document(
        other_version.version_id,
        _make_parsed_document(version_id=other_version.version_id),
    )
    parsing_repo.save_quality_assessment(
        other_parsed.parsed_document_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.PASS,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
        ),
    )

    results = parsing_repo.list_passed_versions(
        "dataset_a",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
    )
    assert len(results) == 7
    assert [doc.source_id for doc, _, _ in results] == [f"doc_{idx:02d}.txt" for idx in range(7)]
    assert all(doc.dataset_id == "dataset_a" for doc, _, _ in results)

    ingestion_repo.mark_documents_inactive("dataset_a", [passed_docs[0].document_id])
    after_deactivation = parsing_repo.list_passed_versions(
        "dataset_a",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
    )
    assert len(after_deactivation) == 6
    assert all(doc.document_id != passed_docs[0].document_id for doc, _, _ in after_deactivation)

    ingestion_repo.create_document_version(
        passed_docs[1].document_id, 2, "e" * 64, "raw/a/1_v2.txt", 15, ".txt", {}
    )
    after_unparsed_revision = parsing_repo.list_passed_versions(
        "dataset_a",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
    )
    assert len(after_unparsed_revision) == 5
    assert all(
        doc.document_id != passed_docs[1].document_id for doc, _, _ in after_unparsed_revision
    )

    assert (
        parsing_repo.list_passed_versions(
            "dataset_a",
            parser_name=PARSER_NAME,
            parser_version=PARSER_VERSION,
            parser_config_hash="b" * 64,
            normalization_version=NORM_VERSION,
        )
        == []
    )
    assert (
        len(
            parsing_repo.list_passed_versions(
                "dataset_a",
                parser_name=PARSER_NAME,
                parser_version=PARSER_VERSION,
                parser_config_hash=PARSER_CONFIG_HASH,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
            )
        )
        == 5
    )
    assert (
        parsing_repo.list_passed_versions(
            "dataset_a",
            parser_name=PARSER_NAME,
            parser_version=PARSER_VERSION,
            parser_config_hash=PARSER_CONFIG_HASH,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH_ALT,
        )
        == []
    )
    db_session.commit()


@pytest.mark.integration
def test_append_only_quality_assessment_history_and_partial_unique_guard(
    db_session: Session,
    tmp_path: Path,
) -> None:
    ingestion_repo = IngestionRepository(db_session)
    parsing_repo = ParsingRepository(db_session)
    _register_dataset(ingestion_repo, tmp_path, "review_ds")

    doc_one = ingestion_repo.create_document("review_ds", "first.txt", "first.txt")
    v_one = ingestion_repo.create_document_version(
        doc_one.document_id, 1, "1" * 64, "raw/review/1.txt", 10, ".txt", {}
    )
    parsed_one = parsing_repo.save_parsed_document(
        v_one.version_id,
        _make_parsed_document(version_id=v_one.version_id),
    )

    doc_two = ingestion_repo.create_document("review_ds", "second.txt", "second.txt")
    v_two = ingestion_repo.create_document_version(
        doc_two.document_id, 1, "2" * 64, "raw/review/2.txt", 10, ".txt", {}
    )
    parsed_two = parsing_repo.save_parsed_document(
        v_two.version_id,
        _make_parsed_document(version_id=v_two.version_id),
    )

    review_record = parsing_repo.save_quality_assessment(
        parsed_one.parsed_document_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.REVIEW,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
            findings=[
                QualityFinding(
                    check_name="ocr_coverage",
                    severity=QualitySeverity.WARNING,
                    message="Figure text requires manual verification.",
                    block_index=1,
                    page_number=1,
                    source_ref="page:1#block:1",
                )
            ],
        ),
    )
    assert (
        parsing_repo.list_passed_versions(
            "review_ds",
            parser_name=PARSER_NAME,
            parser_version=PARSER_VERSION,
            parser_config_hash=PARSER_CONFIG_HASH,
            normalization_version=NORM_VERSION,
        )
        == []
    )

    with pytest.raises(ValueError, match="parent_assessment_id"):
        parsing_repo.save_quality_assessment(
            parsed_two.parsed_document_id,
            DocumentQualityAssessmentSchema(
                decision=QualityDecision.PASS,
                normalization_version=NORM_VERSION,
                quality_config_hash=QUALITY_CONFIG_HASH,
                parent_assessment_id=review_record.assessment_id,
                review_reason="Cross-document parent must fail.",
            ),
        )

    approved_record = parsing_repo.save_quality_assessment(
        parsed_one.parsed_document_id,
        DocumentQualityAssessmentSchema(
            decision=QualityDecision.PASS,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
            review_reason="Manual review confirmed table values match source.",
            parent_assessment_id=review_record.assessment_id,
        ),
    )
    db_session.commit()

    current = parsing_repo.get_current_assessment(parsed_one.parsed_document_id, NORM_VERSION)
    assert current is not None
    assert current.assessment_id == approved_record.assessment_id
    assert current.decision == QualityDecision.PASS.value
    assert current.parent_assessment_id == review_record.assessment_id
    assert current.review_reason == "Manual review confirmed table values match source."
    assert current.is_current is True

    history = parsing_repo.list_assessment_history(parsed_one.parsed_document_id, NORM_VERSION)
    assert [row.assessment_id for row in history] == [
        review_record.assessment_id,
        approved_record.assessment_id,
    ]
    assert [row.decision for row in history] == [
        QualityDecision.REVIEW.value,
        QualityDecision.PASS.value,
    ]
    assert [row.is_current for row in history] == [False, True]

    passed = parsing_repo.list_passed_versions(
        "review_ds",
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        parser_config_hash=PARSER_CONFIG_HASH,
        normalization_version=NORM_VERSION,
    )
    assert [(doc.document_id, ver.version_id) for doc, ver, _ in passed] == [
        (doc_one.document_id, v_one.version_id)
    ]

    db_session.add(
        DocumentQualityAssessment(
            parsed_document_id=parsed_one.parsed_document_id,
            normalization_version=NORM_VERSION,
            quality_config_hash=QUALITY_CONFIG_HASH,
            decision=QualityDecision.REVIEW.value,
            is_current=True,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
