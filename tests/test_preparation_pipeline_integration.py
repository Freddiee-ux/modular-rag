"""Isolated PostgreSQL integration tests for PreparationPipeline and CLI preparation."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as DocxDocument
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from rag import cli
from rag.core.config import DatasetPipelineConfig, ImageProcessingMode, Settings
from rag.ingestion.pipeline import IngestionPipeline
from rag.models import ParsedDocumentRecord
from rag.parsing import pipeline as pipeline_module
from rag.parsing.pipeline import PreparationPipeline
from rag.parsing.repository import ParsingRepository
from rag.parsing.schemas import (
    PreparationItemResult,
    PreparationReport,
    QualityDecision,
)


def _build_integration_config(
    tmp_path: Path,
    *,
    dataset_id: str,
    review_on_unextracted_visuals: bool = False,
) -> DatasetPipelineConfig:
    source = tmp_path / f"{dataset_id}_source"
    source.mkdir(parents=True, exist_ok=True)
    return DatasetPipelineConfig.model_validate(
        {
            "dataset": {"id": dataset_id, "name": f"Dataset {dataset_id}"},
            "source": {"type": "local", "path": source},
            "storage": {"raw_path": tmp_path / f"{dataset_id}_raw"},
            "ingestion": {"allowed_extensions": [".txt", ".md", ".docx"]},
            "normalization": {
                "review_on_unextracted_visuals": review_on_unextracted_visuals,
            },
        }
    )


def _write_synthetic_docx(path: Path, title: str, body: str) -> None:
    doc = DocxDocument()
    doc.add_heading(title, level=1)
    doc.add_paragraph(body)
    doc.save(path)


@pytest.mark.integration
def test_integration_prepare_isolation_idempotency_norm_bump_and_revalidation(
    tmp_path: Path,
    migrated_db_engine: Engine,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_a = _build_integration_config(
        tmp_path,
        dataset_id="dataset_a",
        review_on_unextracted_visuals=True,
    )
    config_b = _build_integration_config(tmp_path, dataset_id="dataset_b")
    config_a.parsing.image_mode = ImageProcessingMode.NONE
    config_b.parsing.image_mode = ImageProcessingMode.NONE

    (config_a.source.path / "guide.txt").write_text(
        "Operational guide code AB-12 with deviation -0,05 m3/s and 14 days SLA.",
        encoding="utf-8",
    )
    (config_a.source.path / "diagram.md").write_text(
        "# Visual Note\n\nProcedures for AB-12 verification.\n\n![diagram](missing.png)\n",
        encoding="utf-8",
    )
    _write_synthetic_docx(
        config_a.source.path / "manual.docx",
        "Manual",
        "Detailed operational steps for dataset A with code GEN-99.",
    )
    (config_a.source.path / "corrupt.docx").write_bytes(b"not a valid zip archive")

    (config_b.source.path / "guide.txt").write_text(
        "Dataset B independent guide with reference code OPS-77 and limit 30 days.",
        encoding="utf-8",
    )
    (config_b.source.path / "notes.md").write_text(
        "# Dataset B Notes\n\nVerification checklist for dataset B operations.\n",
        encoding="utf-8",
    )

    assert IngestionPipeline(config_a, migrated_db_engine).sync_folder("dataset_a").new == 4
    assert IngestionPipeline(config_b, migrated_db_engine).sync_folder("dataset_b").new == 2

    prep_a = PreparationPipeline(config_a, migrated_db_engine)
    prep_b = PreparationPipeline(config_b, migrated_db_engine)

    report_a = prep_a.prepare_dataset("dataset_a")
    report_b = prep_b.prepare_dataset("dataset_b")

    assert (
        report_a.processed,
        report_a.skipped,
        report_a.passed,
        report_a.review,
        report_a.failed,
    ) == (4, 0, 2, 1, 1)
    assert report_a.visual_limitations_total == 1
    assert (
        report_b.processed,
        report_b.skipped,
        report_b.passed,
        report_b.review,
        report_b.failed,
    ) == (2, 0, 2, 0, 0)

    repo = ParsingRepository(db_session)
    passed_a = repo.list_passed_versions(
        "dataset_a",
        parser_name=report_a.parser_name,
        parser_version=report_a.parser_version,
        parser_config_hash=report_a.parser_config_hash,
        normalization_version="norm-v1",
        quality_config_hash=config_a.normalization.config_hash(),
    )
    passed_b = repo.list_passed_versions(
        "dataset_b",
        parser_name=report_b.parser_name,
        parser_version=report_b.parser_version,
        parser_config_hash=report_b.parser_config_hash,
        normalization_version="norm-v1",
        quality_config_hash=config_b.normalization.config_hash(),
    )
    assert [doc.source_id for doc, _, _ in passed_a] == ["guide.txt", "manual.docx"]
    assert [doc.source_id for doc, _, _ in passed_b] == ["guide.txt", "notes.md"]
    assert all(doc.dataset_id == "dataset_a" for doc, _, _ in passed_a)
    assert all(doc.dataset_id == "dataset_b" for doc, _, _ in passed_b)

    parsed_count_before = db_session.scalar(
        select(func.count(ParsedDocumentRecord.parsed_document_id))
    )
    assert parsed_count_before == 6

    parse_document = pipeline_module.parse_document

    def retry_only_failed(path: Path, **kwargs):
        assert path.name == "corrupt.docx"
        return parse_document(path, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(pipeline_module, "parse_document", retry_only_failed)

        repeat_a = prep_a.prepare_dataset("dataset_a")
        assert (
            repeat_a.processed,
            repeat_a.skipped,
            repeat_a.passed,
            repeat_a.review,
            repeat_a.failed,
        ) == (1, 3, 2, 1, 1)

        config_a.normalization.rule_version = "norm-v2"
        bumped_a = prep_a.prepare_dataset("dataset_a")
        assert (
            bumped_a.processed,
            bumped_a.skipped,
            bumped_a.passed,
            bumped_a.review,
            bumped_a.failed,
        ) == (4, 0, 2, 1, 1)
        assert bumped_a.normalization_version == "norm-v2"

    parsed_count_after = db_session.scalar(
        select(func.count(ParsedDocumentRecord.parsed_document_id))
    )
    assert parsed_count_after == parsed_count_before + 2
    corrupt_item = next(item for item in bumped_a.items if item.source_id == "corrupt.docx")
    corrupt_attempts = db_session.scalars(
        select(ParsedDocumentRecord).where(
            ParsedDocumentRecord.version_id == corrupt_item.version_id
        )
    ).all()
    assert len(corrupt_attempts) == 3
    assert sum(attempt.is_current for attempt in corrupt_attempts) == 1

    review_item = next(item for item in bumped_a.items if item.source_id == "diagram.md")
    approved = prep_a.revalidate_version(
        "dataset_a",
        review_item.version_id,
        reason="Missing diagram confirmed non-essential",
        approve_review=True,
    )
    assert approved.quality_decision == QualityDecision.PASS

    db_session.expire_all()
    passed_a_v2 = repo.list_passed_versions(
        "dataset_a",
        parser_name=report_a.parser_name,
        parser_version=report_a.parser_version,
        parser_config_hash=report_a.parser_config_hash,
        normalization_version="norm-v2",
        quality_config_hash=config_a.normalization.config_hash(),
    )
    assert [doc.source_id for doc, _, _ in passed_a_v2] == [
        "diagram.md",
        "guide.txt",
        "manual.docx",
    ]


@pytest.mark.integration
def test_integration_cli_prepare_and_revalidate_with_image_mode_override(
    tmp_path: Path,
    migrated_db_engine: Engine,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _build_integration_config(
        tmp_path,
        dataset_id="cli_prep",
        review_on_unextracted_visuals=True,
    )
    # Keep default YAML image_mode=ocr while overriding both prepare and revalidate via CLI.
    assert config.parsing.image_mode == ImageProcessingMode.OCR

    (config.source.path / "clean.txt").write_text(
        "Clean operational policy text for CLI preparation round trip.",
        encoding="utf-8",
    )
    (config.source.path / "visual.md").write_text(
        "# Visual Policy\n\nIncludes figure reference below.\n\n![chart](missing.png)\n",
        encoding="utf-8",
    )
    assert IngestionPipeline(config, migrated_db_engine).sync_folder("cli_prep").new == 2

    config_path = tmp_path / "dataset.yaml"
    config_path.write_text(config.model_dump_json(), encoding="utf-8")

    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: migrated_db_engine)
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )

    runner = CliRunner()
    prep_result = runner.invoke(
        cli.app,
        ["prepare", "-c", str(config_path), "--image-mode", "none"],
    )
    assert prep_result.exit_code == 0, prep_result.output
    report = PreparationReport.model_validate_json(prep_result.stdout)
    assert (report.processed, report.passed, report.review, report.failed) == (2, 1, 1, 0)

    review_item = next(item for item in report.items if item.source_id == "visual.md")
    reval_result = runner.invoke(
        cli.app,
        [
            "revalidate",
            "-c",
            str(config_path),
            "--version-id",
            str(review_item.version_id),
            "--reason",
            "Approved via CLI integration test",
            "--approve-review",
            "--image-mode",
            "none",
        ],
    )
    assert reval_result.exit_code == 0, reval_result.output
    revalidated = PreparationItemResult.model_validate_json(reval_result.stdout)
    assert revalidated.version_id == review_item.version_id
    assert revalidated.quality_decision == QualityDecision.PASS
