"""Unit tests for PreparationPipeline using an in-memory transactional double."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

import rag.parsing as parsing_pkg
from rag.core.config import DatasetPipelineConfig, ImageProcessingMode, get_project_root
from rag.ingestion.hashing import calculate_file_hash
from rag.ingestion.storage import LocalRawStorage
from rag.parsing import pipeline as pipeline_module
from rag.parsing.pipeline import PreparationPipeline
from rag.parsing.schemas import (
    BlockType,
    DocumentQualityAssessment,
    NormalizedBlock,
    ParsedBlock,
    ParsedDocument,
    ParseStatus,
    QualityDecision,
    VisualLimitation,
    VisualStatus,
)


class _ExpirableRecord(SimpleNamespace):
    """Fails loudly if an ORM target object is read after session.rollback()."""

    _expired: bool = False

    def __getattribute__(self, name: str) -> Any:
        if (
            name != "_expired"
            and not name.startswith("__")
            and object.__getattribute__(self, "_expired")
        ):
            raise RuntimeError(f"Accessed expired ORM attribute '{name}' after rollback.")
        return object.__getattribute__(self, name)


class _FakeDatabase:
    def __init__(self) -> None:
        self.committed: dict[str, Any] = {
            "documents": [],
            "parsed_documents": {},
            "parsed_blocks": {},
            "normalized_blocks": {},
            "assessments": {},
        }
        self.locks: set[str] = set()
        self.get_parsed_blocks_calls = 0

    @contextmanager
    def connect(self) -> Any:
        yield _FakeConnection(self)


class _FakeConnection:
    def __init__(self, db: _FakeDatabase) -> None:
        self.db, self.invalidated, self.held_locks = db, False, set()

    def invalidate(self) -> None:
        self.invalidated = True
        self.db.locks.difference_update(self.held_locks)
        self.held_locks.clear()


class _FakeSession:
    def __init__(self, bind: _FakeConnection, expire_on_commit: bool = False) -> None:
        self._bind = bind
        self.state = copy.deepcopy(bind.db.committed)
        self.loaded_targets: list[_ExpirableRecord] = []

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def get_bind(self) -> _FakeConnection:
        return self._bind

    def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        if "pg_try_advisory_lock" in str(statement) and params is not None:
            key = params["lock_key"]
            if key in self._bind.db.locks:
                return False
            self._bind.db.locks.add(key)
            self._bind.held_locks.add(key)
            return True
        raise AssertionError(f"Unexpected scalar SQL: {statement}")

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        if "pg_advisory_unlock" in str(statement) and params is not None:
            self._bind.db.locks.discard(params["lock_key"])
            self._bind.held_locks.discard(params["lock_key"])
            return None
        raise AssertionError(f"Unexpected execute SQL: {statement}")

    def commit(self) -> None:
        self._bind.db.committed = copy.deepcopy(self.state)

    def rollback(self) -> None:
        for obj in self.loaded_targets:
            object.__setattr__(obj, "_expired", True)
        self.state = copy.deepcopy(self._bind.db.committed)


class _FakeRepository:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session

    def list_active_latest_versions(
        self, dataset_id: str, *, version_id: uuid.UUID | None = None
    ) -> list[tuple[_ExpirableRecord, _ExpirableRecord]]:
        active = [
            (doc, ver)
            for doc, ver in self.session.state["documents"]
            if doc.dataset_id == dataset_id and doc.is_active
        ]
        if version_id is not None:
            selected = [(doc, ver) for doc, ver in active if ver.version_id == version_id]
            if not selected:
                raise ValueError(
                    f"Version '{version_id}' does not belong to an active document in dataset "
                    f"'{dataset_id}'."
                )
        else:
            latest: dict[uuid.UUID, tuple[_ExpirableRecord, _ExpirableRecord]] = {}
            for doc, ver in active:
                prev = latest.get(doc.document_id)
                if prev is None or ver.version_number > prev[1].version_number:
                    latest[doc.document_id] = (doc, ver)
            selected = sorted(latest.values(), key=lambda pair: pair[0].source_id)
        for doc, ver in selected:
            self.session.loaded_targets.extend([doc, ver])
        return selected

    def get_parsed_document(
        self, version_id: uuid.UUID, parser_name: str, parser_version: str, parser_config_hash: str
    ) -> SimpleNamespace | None:
        key = (version_id, parser_name, parser_version, parser_config_hash)
        for rec in self.session.state["parsed_documents"].values():
            profile = (rec.version_id, rec.parser_name, rec.parser_version, rec.parser_config_hash)
            if rec.is_current and profile == key:
                return rec
        return None

    def save_parsed_document(
        self,
        version_id: uuid.UUID,
        parsed: ParsedDocument,
        *,
        supersedes: SimpleNamespace | None = None,
    ) -> SimpleNamespace:
        if supersedes is not None:
            supersedes.is_current = False
        record_id = uuid.uuid4()
        dumped = parsed.model_dump(mode="json")
        record = SimpleNamespace(
            parsed_document_id=record_id,
            version_id=version_id,
            is_current=True,
            **{k: dumped[k] for k in dumped if k not in ("version_id", "blocks")},
        )
        self.session.state["parsed_documents"][record_id] = record
        self.session.state["parsed_blocks"][record_id] = [
            SimpleNamespace(
                parsed_block_id=uuid.uuid4(),
                parsed_document_id=record_id,
                block_metadata=dict(b.metadata),
                **{k: v for k, v in b.model_dump(mode="json").items() if k != "metadata"},
            )
            for b in parsed.blocks
        ]
        return record

    def get_parsed_blocks(self, parsed_document_id: uuid.UUID) -> list[SimpleNamespace]:
        self.session.get_bind().db.get_parsed_blocks_calls += 1
        return list(self.session.state["parsed_blocks"].get(parsed_document_id, []))

    def count_parsed_blocks(self, parsed_document_id: uuid.UUID) -> int:
        return len(self.session.state["parsed_blocks"].get(parsed_document_id, []))

    def save_normalized_blocks(
        self, parsed_document_id: uuid.UUID, normalized_blocks: Sequence[NormalizedBlock]
    ) -> list[SimpleNamespace]:
        if not normalized_blocks:
            return []
        by_index = {b.block_index: b for b in normalized_blocks}
        key = (parsed_document_id, normalized_blocks[0].normalization_version)
        if key in self.session.state["normalized_blocks"]:
            raise ValueError("Duplicate normalized blocks for normalization version.")
        records = [
            SimpleNamespace(
                normalized_block_id=uuid.uuid4(),
                parsed_block_id=row.parsed_block_id,
                normalization_version=key[1],
                normalized_text=by_index[row.block_index].normalized_text,
                span_map=[s.model_dump(mode="json") for s in by_index[row.block_index].span_map],
                warnings=list(by_index[row.block_index].warnings),
            )
            for row in self.session.state["parsed_blocks"].get(parsed_document_id, [])
        ]
        self.session.state["normalized_blocks"][key] = records
        return records

    def get_normalized_blocks(
        self, parsed_document_id: uuid.UUID, normalization_version: str
    ) -> list[SimpleNamespace]:
        return list(
            self.session.state["normalized_blocks"].get(
                (parsed_document_id, normalization_version), []
            )
        )

    def get_current_assessment(
        self, parsed_document_id: uuid.UUID, normalization_version: str
    ) -> SimpleNamespace | None:
        rows = self.session.state["assessments"].get(
            (parsed_document_id, normalization_version), []
        )
        return next((rec for rec in rows if rec.is_current), None)

    def save_quality_assessment(
        self, parsed_document_id: uuid.UUID, assessment: DocumentQualityAssessment
    ) -> SimpleNamespace:
        quality_hash = (assessment.quality_config_hash or "").strip()
        if not quality_hash:
            raise ValueError("quality_config_hash must be a non-blank string.")
        history = self.session.state["assessments"].setdefault(
            (parsed_document_id, assessment.normalization_version), []
        )
        current = next((entry for entry in history if entry.is_current), None)
        if current is not None:
            if assessment.parent_assessment_id != current.assessment_id:
                raise ValueError("parent_assessment_id must match current assessment_id.")
            if not (assessment.review_reason and assessment.review_reason.strip()):
                raise ValueError("review_reason must be non-blank when replacing current.")
            current.is_current = False
        record = SimpleNamespace(
            assessment_id=uuid.uuid4(),
            parsed_document_id=parsed_document_id,
            normalization_version=assessment.normalization_version,
            quality_config_hash=quality_hash,
            decision=assessment.decision.value,
            findings=[f.model_dump(mode="json") for f in assessment.findings],
            review_reason=assessment.review_reason,
            parent_assessment_id=assessment.parent_assessment_id,
            is_current=True,
        )
        history.append(record)
        return record


def _build_unit_config(
    tmp_path: Path, *, dataset_id: str = "sample", review_on_unextracted_visuals: bool = False
) -> DatasetPipelineConfig:
    source = tmp_path / f"{dataset_id}_source"
    source.mkdir(parents=True, exist_ok=True)
    return DatasetPipelineConfig.model_validate(
        {
            "dataset": {"id": dataset_id, "name": f"Dataset {dataset_id}"},
            "source": {"type": "local", "path": source},
            "storage": {"raw_path": tmp_path / f"{dataset_id}_raw"},
            "ingestion": {"allowed_extensions": [".txt", ".md", ".docx"]},
            "normalization": {"review_on_unextracted_visuals": review_on_unextracted_visuals},
        }
    )


def _add_managed_version(
    db: _FakeDatabase, config: DatasetPipelineConfig, *, source_id: str, content: bytes
) -> tuple[_ExpirableRecord, _ExpirableRecord]:
    source_file = config.source.path / source_id
    source_file.parent.mkdir(parents=True, exist_ok=True)
    source_file.write_bytes(content)
    doc_id, ver_id, content_hash = uuid.uuid4(), uuid.uuid4(), calculate_file_hash(source_file)
    stored = LocalRawStorage(config.storage.raw_path).save_document(
        source_file, doc_id, 1, source_file.name, expected_hash=content_hash
    )
    doc = _ExpirableRecord(
        document_id=doc_id, dataset_id=config.dataset.id, source_id=source_id, is_active=True
    )
    ver = _ExpirableRecord(
        version_id=ver_id,
        document_id=doc_id,
        version_number=1,
        content_hash=content_hash,
        storage_path=str(stored),
        file_type=source_file.suffix.lower(),
    )
    db.committed["documents"].append((doc, ver))
    return doc, ver


def _make_parsed(config: Any, version_id: uuid.UUID | None, **overrides: Any) -> ParsedDocument:
    defaults: dict[str, Any] = {
        "version_id": version_id,
        "parser_name": "docling-slim",
        "parser_version": "2.0.0-test",
        "parser_config_hash": config.config_hash(),
        "detected_format": "txt",
        "status": ParseStatus.SUCCESS,
        "duration_ms": 4,
    }
    return ParsedDocument(**(defaults | overrides))


def _parse_text_file(
    file_path: Path, *, config: Any, version_id: uuid.UUID | None = None, **kwargs: Any
) -> ParsedDocument:
    block = ParsedBlock(
        block_index=0,
        block_type=BlockType.PARAGRAPH,
        raw_text=file_path.read_text(encoding="utf-8"),
        source_ref="#/texts/0",
    )
    return _make_parsed(config, version_id, blocks=[block])


def _patch_unit_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    parse_fn: Any = None,
    converter_factory: Any = None,
) -> SimpleNamespace:
    hooks = SimpleNamespace(converter_builds=0, parse_calls=[], sentinel=object())

    def default_converter(_cfg: Any, **kwargs: Any) -> object:
        hooks.converter_builds += 1
        return hooks.sentinel

    def default_parse(file_path: Path, **kwargs: Any) -> ParsedDocument:
        hooks.parse_calls.append((file_path, kwargs.get("expected_hash"), kwargs.get("converter")))
        return _parse_text_file(file_path, **kwargs)

    monkeypatch.setattr(pipeline_module, "Session", _FakeSession)
    monkeypatch.setattr(pipeline_module, "ParsingRepository", _FakeRepository)
    monkeypatch.setattr(pipeline_module, "get_parser_version", lambda: "2.0.0-test")
    monkeypatch.setattr(
        pipeline_module, "build_docling_converter", converter_factory or default_converter
    )
    monkeypatch.setattr(pipeline_module, "parse_document", parse_fn or default_parse)
    return hooks


def test_public_exports_in_rag_parsing() -> None:
    assert parsing_pkg.__all__ == sorted(parsing_pkg.__all__)
    required = {
        "PARSER_NAME",
        "PreparationPipeline",
        "ParsingRepository",
        "assess_document_quality",
        "build_docling_converter",
        "get_parser_version",
        "map_norm_span_to_raw",
        "normalize_blocks",
        "normalize_text_with_spans",
        "parse_document",
        "revalidate_assessment",
    }
    assert required.issubset(set(parsing_pkg.__all__))
    assert all(hasattr(parsing_pkg, name) for name in parsing_pkg.__all__)


def test_prepare_and_revalidate_fail_fast_on_bad_runtime_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="does not match"):
        pipeline.prepare_dataset("other")

    config.parsing.image_mode = ImageProcessingMode.VLM
    with pytest.raises(ValueError, match="VLM"):
        pipeline.prepare_dataset("sample")

    config.parsing.image_mode = ImageProcessingMode.OCR
    config.parsing.enable_remote_services = True
    with pytest.raises(ValueError, match="only permitted when image_mode='vlm'"):
        pipeline.prepare_dataset("sample")

    config.parsing.enable_remote_services = False
    with pytest.raises(ValueError, match="non-blank review reason"):
        pipeline.revalidate_version("sample", uuid.uuid4(), reason="   ")
    assert not db.locks


def _report_counts(report: Any) -> tuple[int, int, int, int, int]:
    return (report.processed, report.skipped, report.passed, report.review, report.failed)


def test_prepare_dataset_idempotent_skip_uses_block_count_and_lazy_converter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(
        db, config, source_id="alpha.txt", content=b"Alpha guidance with code AB-12 and -0,05 m3/s."
    )
    _add_managed_version(
        db, config, source_id="beta.txt", content=b"Beta guidance with code GEN-99 and 14 days."
    )
    hooks = _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    assert _report_counts(pipeline.prepare_dataset("sample")) == (2, 0, 2, 0, 0)
    assert hooks.converter_builds == 1 and len(hooks.parse_calls) == 2
    assert all(call[1] is not None and call[2] is hooks.sentinel for call in hooks.parse_calls)

    db.get_parsed_blocks_calls = 0
    second = pipeline.prepare_dataset("sample")
    assert _report_counts(second) == (0, 2, 2, 0, 0)
    assert all(item.skipped and item.block_count == 1 for item in second.items)
    assert (db.get_parsed_blocks_calls, hooks.converter_builds, len(hooks.parse_calls)) == (0, 1, 2)


def test_prepare_dataset_reuses_parsed_blocks_on_normalization_version_bump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(
        db, config, source_id="guide.txt", content=b"Operational   guide  for AB-12 tolerance."
    )
    hooks = _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    assert pipeline.prepare_dataset("sample").processed == 1
    assert (hooks.converter_builds, len(hooks.parse_calls)) == (1, 1)

    config.normalization.rule_version = "norm-v2"
    second = pipeline.prepare_dataset("sample")
    assert _report_counts(second) == (1, 0, 1, 0, 0)
    assert second.normalization_version == "norm-v2"
    assert (hooks.converter_builds, len(hooks.parse_calls)) == (1, 1)
    assert len(db.committed["parsed_documents"]) == 1

    parsed_id = next(iter(db.committed["parsed_documents"]))
    assert (parsed_id, "norm-v1") in db.committed["normalized_blocks"]
    assert (parsed_id, "norm-v2") in db.committed["normalized_blocks"]
    assert pipeline.prepare_dataset("sample").skipped == 1


def test_prepare_dataset_reassesses_when_quality_config_thresholds_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(
        db, config, source_id="policy.txt", content=b"Valid operational summary text."
    )
    hooks = _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    assert _report_counts(pipeline.prepare_dataset("sample")) == (1, 0, 1, 0, 0)
    assert len(hooks.parse_calls) == 1

    config.normalization.min_non_whitespace_chars = 100
    assert _report_counts(pipeline.prepare_dataset("sample")) == (1, 0, 0, 1, 0)
    assert len(hooks.parse_calls) == 1

    parsed_id = next(iter(db.committed["parsed_documents"]))
    history = db.committed["assessments"][(parsed_id, "norm-v1")]
    assert [entry.decision for entry in history] == ["PASS", "REVIEW"]
    assert [entry.is_current for entry in history] == [False, True]
    assert history[1].parent_assessment_id == history[0].assessment_id
    assert history[1].review_reason == "quality_config_changed"
    assert history[1].quality_config_hash == config.normalization.config_hash()
    assert history[1].quality_config_hash != history[0].quality_config_hash
    assert pipeline.prepare_dataset("sample").skipped == 1


def test_prepare_dataset_missing_raw_file_recovers_on_subsequent_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    payload = b"Content that vanishes temporarily from managed raw storage."
    _, missing_ver = _add_managed_version(db, config, source_id="a_missing.txt", content=payload)
    _add_managed_version(
        db, config, source_id="b_valid.txt", content=b"Valid managed document with enough text."
    )
    raw_file = Path(missing_ver.storage_path)
    raw_file.unlink()

    _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    first = pipeline.prepare_dataset("sample")
    assert _report_counts(first) == (2, 0, 1, 0, 1)
    missing_item, valid_item = first.items
    assert missing_item.parse_status == ParseStatus.FAILED
    assert missing_item.quality_decision == QualityDecision.FAILED
    assert missing_item.error_message == "Managed raw file unavailable or invalid."
    assert valid_item.quality_decision == QualityDecision.PASS
    assert len(db.committed["parsed_documents"]) == 1

    raw_file.write_bytes(payload)
    assert _report_counts(pipeline.prepare_dataset("sample")) == (1, 1, 2, 0, 0)
    assert len(db.committed["parsed_documents"]) == 2


@pytest.mark.parametrize(
    ("visual_status", "reason"),
    [
        (None, None),
        (VisualStatus.OCR_FAILED, "ocr_conversion_failed"),
        (VisualStatus.VLM_FAILED, "vlm_request_failed"),
    ],
    ids=["parse-failed", "ocr-failed", "vlm-failed"],
)
def test_prepare_retries_document_and_image_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    visual_status: VisualStatus | None,
    reason: str | None,
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _, version = _add_managed_version(
        db, config, source_id="guide.txt", content=b"Operational procedure with enough text."
    )
    if visual_status is not None:
        config.parsing.image_mode = (
            ImageProcessingMode.OCR
            if visual_status == VisualStatus.OCR_FAILED
            else ImageProcessingMode.VLM
        )
        config.parsing.vlm_api_url = "http://localhost/v1/chat/completions"

    def fail_once(file_path: Path, **kwargs: Any) -> ParsedDocument:
        if db.committed["parsed_documents"]:
            return _parse_text_file(file_path, **kwargs)
        if reason is None:
            return _make_parsed(
                config.parsing,
                version.version_id,
                status=ParseStatus.FAILED,
                error_message="Temporary conversion failure",
            )
        assert visual_status is not None
        parsed = _parse_text_file(file_path, **kwargs)
        image = ParsedBlock(
            block_index=1,
            block_type=BlockType.IMAGE,
            raw_text="",
            source_ref="#/pictures/0",
            visual_status=visual_status,
        )
        parsed.blocks.append(image)
        parsed.visual_limitations.append(
            VisualLimitation(block_index=1, source_ref=image.source_ref, reason=reason)
        )
        return parsed

    _patch_unit_pipeline(monkeypatch, parse_fn=fail_once)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    first = pipeline.prepare_dataset("sample")
    assert first.failed == (reason is None)
    assert first.visual_limitations_total == (reason is not None)

    recovered = pipeline.prepare_dataset("sample")
    assert (recovered.processed, recovered.passed, recovered.visual_limitations_total) == (1, 1, 0)
    assert pipeline.prepare_dataset("sample").skipped == 1
    old, current = db.committed["parsed_documents"].values()
    assert old.version_id == current.version_id == version.version_id
    assert (old.is_current, current.is_current) == (False, True)


def test_prepare_dataset_propagates_converter_init_error_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(db, config, source_id="a.txt", content=b"First document text content.")
    _add_managed_version(db, config, source_id="b.txt", content=b"Second document text content.")
    attempts = 0

    def broken_converter(_cfg: Any, **kwargs: Any) -> object:
        nonlocal attempts
        attempts += 1
        raise OSError("Local Docling model artifacts not found")

    _patch_unit_pipeline(monkeypatch, converter_factory=broken_converter)

    with pytest.raises(OSError, match="Local Docling model artifacts not found"):
        PreparationPipeline(config, db).prepare_dataset("sample")  # type: ignore[arg-type]

    assert attempts == 1 and not db.locks


def test_prepare_dataset_rolls_back_without_touching_expired_orm_objects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(
        db, config, source_id="a_first.txt", content=b"First document triggers transient error."
    )
    _add_managed_version(
        db, config, source_id="b_second.txt", content=b"Second document persists cleanly after."
    )
    _patch_unit_pipeline(monkeypatch)

    original_save = _FakeRepository.save_quality_assessment
    failed_once = False

    def fail_first_save(
        self: _FakeRepository, parsed_document_id: uuid.UUID, assessment: DocumentQualityAssessment
    ) -> SimpleNamespace:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise OperationalError("INSERT", {}, Exception("transient db error"))
        return original_save(self, parsed_document_id, assessment)

    monkeypatch.setattr(_FakeRepository, "save_quality_assessment", fail_first_save)

    report = PreparationPipeline(config, db).prepare_dataset("sample")  # type: ignore[arg-type]
    assert (report.processed, report.passed, report.failed) == (2, 1, 1)
    assert report.items[0].quality_decision == QualityDecision.FAILED
    assert report.items[1].quality_decision == QualityDecision.PASS
    assert len(db.committed["parsed_documents"]) == 1

    def fail_and_invalidate(
        self: _FakeRepository, parsed_document_id: uuid.UUID, assessment: DocumentQualityAssessment
    ) -> SimpleNamespace:
        self.session.get_bind().invalidate()
        raise OperationalError("INSERT", {}, Exception("connection dropped"))

    monkeypatch.setattr(_FakeRepository, "save_quality_assessment", fail_and_invalidate)
    with pytest.raises(OperationalError):
        PreparationPipeline(config, db).prepare_dataset("sample")  # type: ignore[arg-type]
    assert not db.locks


def test_prepare_dataset_enforces_and_releases_advisory_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _patch_unit_pipeline(monkeypatch)
    db.locks.add("prepare:sample")

    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="already running"):
        pipeline.prepare_dataset("sample")

    db.locks.remove("prepare:sample")
    assert pipeline.prepare_dataset("sample").items == []
    assert not db.locks


def test_revalidate_version_transitions_review_and_rejects_failed_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _FakeDatabase()
    config = _build_unit_config(tmp_path, review_on_unextracted_visuals=True)
    _, review_ver = _add_managed_version(
        db, config, source_id="diagram.md", content=b"Detailed procedures referencing a figure."
    )
    _, failed_ver = _add_managed_version(
        db, config, source_id="broken.pdf", content=b"corrupt pdf payload"
    )
    _, unprepared_ver = _add_managed_version(
        db, config, source_id="unprepared.txt", content=b"Not yet prepared version."
    )

    def fake_parse(
        file_path: Path, *, config: Any, version_id: uuid.UUID | None = None, **kwargs: Any
    ) -> ParsedDocument:
        if file_path.suffix == ".pdf":
            return _make_parsed(
                config,
                version_id,
                detected_format="pdf",
                status=ParseStatus.FAILED,
                error_message="Docling conversion failed (failure).",
            )
        return _make_parsed(
            config,
            version_id,
            detected_format="md",
            blocks=[
                ParsedBlock(
                    block_index=0,
                    block_type=BlockType.PARAGRAPH,
                    raw_text="Detailed procedures referencing a figure.",
                    source_ref="#/texts/0",
                ),
                ParsedBlock(
                    block_index=1,
                    block_type=BlockType.IMAGE,
                    raw_text="",
                    source_ref="#/pictures/0",
                    visual_status=VisualStatus.MISSING_BITMAP,
                ),
            ],
            visual_limitations=[
                VisualLimitation(
                    block_index=1,
                    source_ref="#/pictures/0",
                    reason="embedded_image_bitmap_unavailable",
                )
            ],
        )

    _patch_unit_pipeline(monkeypatch, parse_fn=fake_parse)
    pipeline = PreparationPipeline(config, db)  # type: ignore[arg-type]

    review_prep = pipeline.prepare_dataset("sample", version_id=review_ver.version_id)
    assert (review_prep.review, review_prep.visual_limitations_total) == (1, 1)
    assert pipeline.prepare_dataset("sample", version_id=failed_ver.version_id).failed == 1

    rechecked = pipeline.revalidate_version(
        "sample", review_ver.version_id, reason="Rechecked before sign-off", approve_review=False
    )
    assert rechecked.quality_decision == QualityDecision.REVIEW

    approved = pipeline.revalidate_version(
        "sample",
        review_ver.version_id,
        reason="Figure text verified against source",
        approve_review=True,
    )
    assert approved.quality_decision == QualityDecision.PASS

    parsed_review = next(
        rec
        for rec in db.committed["parsed_documents"].values()
        if rec.version_id == review_ver.version_id
    )
    history = db.committed["assessments"][(parsed_review.parsed_document_id, "norm-v1")]
    assert [entry.decision for entry in history] == ["REVIEW", "REVIEW", "PASS"]
    assert [entry.is_current for entry in history] == [False, False, True]
    assert history[1].parent_assessment_id == history[0].assessment_id
    assert history[2].parent_assessment_id == history[1].assessment_id

    with pytest.raises(ValueError, match="Cannot approve a FAILED document"):
        pipeline.revalidate_version(
            "sample", failed_ver.version_id, reason="Should not override", approve_review=True
        )
    with pytest.raises(ValueError, match="has not been prepared"):
        pipeline.revalidate_version("sample", unprepared_ver.version_id, reason="Missing prep")


def _vlm_pipeline_config(tmp_path: Path, **parsing: Any) -> DatasetPipelineConfig:
    config = _build_unit_config(tmp_path)
    config.parsing.image_mode = ImageProcessingMode.VLM
    config.parsing.enable_remote_services = True
    for name, value in parsing.items():
        setattr(config.parsing, name, value)
    return config


def test_vlm_preparation_forwards_key_and_dataset_cache_dir_without_persisting_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "pipeline-canary-key-5521"
    db, config = _FakeDatabase(), _vlm_pipeline_config(tmp_path)
    _add_managed_version(
        db, config, source_id="alpha.txt", content=b"Alpha guidance with code AB-12."
    )
    converter_kwargs: list[dict[str, Any]] = []
    parse_kwargs: list[dict[str, Any]] = []

    def converter_factory(_cfg: Any, **kwargs: Any) -> object:
        converter_kwargs.append(kwargs)
        return object()

    def parse_fn(file_path: Path, **kwargs: Any) -> ParsedDocument:
        parse_kwargs.append(kwargs)
        return _parse_text_file(file_path, **kwargs)

    _patch_unit_pipeline(monkeypatch, parse_fn=parse_fn, converter_factory=converter_factory)
    pipeline = PreparationPipeline(
        config,
        db,  # type: ignore[arg-type]
        vlm_api_key=SecretStr(secret),
    )

    report = pipeline.prepare_dataset("sample")

    assert _report_counts(report) == (1, 0, 1, 0, 0)
    assert converter_kwargs[0]["vlm_api_key"].get_secret_value() == secret
    assert parse_kwargs[0]["vlm_api_key"].get_secret_value() == secret
    assert parse_kwargs[0]["vlm_cache_dir"] == (
        get_project_root() / "data" / "parsed" / "cache" / "sample"
    )
    assert report.parser_config_hash == config.parsing.config_hash()
    assert secret not in report.model_dump_json()
    assert secret not in repr(db.committed)
    assert secret not in config.model_dump_json()


def test_vlm_preparation_reprocesses_legacy_results_without_discarding_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _vlm_pipeline_config(tmp_path)
    _add_managed_version(db, config, source_id="guide.txt", content=b"Guide for procedure AB-12.")
    hooks = _patch_unit_pipeline(monkeypatch)
    pipeline = PreparationPipeline(config, db, vlm_api_key="test-key")  # type: ignore[arg-type]
    legacy_payload = json.dumps(
        config.parsing.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
    )
    legacy_hash = hashlib.sha256(legacy_payload.encode()).hexdigest()
    with monkeypatch.context() as patch:
        patch.setattr(type(config.parsing), "config_hash", lambda self: legacy_hash)
        legacy = pipeline.prepare_dataset("sample")

    refreshed = pipeline.prepare_dataset("sample")
    rerun = pipeline.prepare_dataset("sample")

    assert refreshed.processed == 1
    assert refreshed.items[0].version_id == legacy.items[0].version_id
    assert rerun.skipped == 1
    assert len(hooks.parse_calls) == 2
    assert len(db.committed["parsed_documents"]) == 2


def test_non_vlm_preparation_passes_no_cache_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, config = _FakeDatabase(), _build_unit_config(tmp_path)
    _add_managed_version(db, config, source_id="alpha.txt", content=b"Alpha guidance with AB-12.")
    parse_kwargs: list[dict[str, Any]] = []

    def parse_fn(file_path: Path, **kwargs: Any) -> ParsedDocument:
        parse_kwargs.append(kwargs)
        return _parse_text_file(file_path, **kwargs)

    _patch_unit_pipeline(monkeypatch, parse_fn=parse_fn)
    PreparationPipeline(config, db).prepare_dataset("sample")  # type: ignore[arg-type]

    assert parse_kwargs[0]["vlm_cache_dir"] is None
    assert parse_kwargs[0]["vlm_api_key"] is None


def test_vlm_preparation_and_revalidation_require_remote_approval_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _FakeDatabase()
    _patch_unit_pipeline(monkeypatch)

    no_key = PreparationPipeline(_vlm_pipeline_config(tmp_path), db)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="VLM_API_KEY"):
        no_key.prepare_dataset("sample")
    with pytest.raises(ValueError, match="VLM_API_KEY"):
        no_key.revalidate_version("sample", uuid.uuid4(), reason="check")

    blank = PreparationPipeline(
        _vlm_pipeline_config(tmp_path),
        db,  # type: ignore[arg-type]
        vlm_api_key=SecretStr("  "),
    )
    with pytest.raises(ValueError, match="VLM_API_KEY"):
        blank.prepare_dataset("sample")

    not_approved = _vlm_pipeline_config(tmp_path, enable_remote_services=False)
    with pytest.raises(ValueError, match="enable_remote_services"):
        PreparationPipeline(not_approved, db, vlm_api_key="key").prepare_dataset(  # type: ignore[arg-type]
            "sample"
        )

    local = _vlm_pipeline_config(
        tmp_path,
        enable_remote_services=False,
        vlm_api_url="http://localhost:11434/v1/chat/completions",
    )
    assert PreparationPipeline(local, db).prepare_dataset("sample").processed == 0  # type: ignore[arg-type]
    assert not db.locks
