import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from alembic import command
from pydantic import ValidationError
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError
from tokenizers import Tokenizer, models, pre_tokenizers, processors
from typer.testing import CliRunner

from rag import cli
from rag.chunking.pipeline import chunk_dataset
from rag.chunking.split import SourceBlock, SourceSpan, evidence_coverage, split_document
from rag.core.config import ChunkingConfig, DatasetPipelineConfig
from rag.ingestion.pipeline import IngestionPipeline
from rag.models import Chunk, ChunkSet, ParsedDocument
from rag.parsing import pipeline as preparation
from rag.parsing.normalization import normalize_text_with_spans


@pytest.fixture
def chunk_tokenizer(tmp_path: Path) -> Tokenizer:
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "[CLS]": 1, "[SEP]": 2}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    tokenizer.post_processor = processors.TemplateProcessing(
        single="[CLS] $A [SEP]", special_tokens=[("[CLS]", 1), ("[SEP]", 2)]
    )
    tokenizer.save(str(tmp_path / "tokenizer.json"))
    return tokenizer


def test_recursive_preserves_pages_unicode_and_evidence(chunk_tokenizer: Tokenizer):
    first, first_map, _ = normalize_text_with_spans("Cafe\u0301 merah hijau")
    second, second_map, _ = normalize_text_with_spans("biru ungu abu putih")
    blocks = [
        SourceBlock("a", first, first_map, 1, "page 1"),
        SourceBlock("b", second, second_map, 2, "page 2"),
    ]
    config = ChunkingConfig(
        tokenizer_path=Path("tokenizer.json"),
        max_tokens=5,
        encoder_max_tokens=7,
        overlap=1,
        document_prefix="passage: ",
    )
    assert config.strategy == "recursive"
    recursive = split_document(blocks, config, chunk_tokenizer)
    cross_page = split_document(
        blocks,
        config.model_copy(update={"max_tokens": 7, "encoder_max_tokens": 10}),
        chunk_tokenizer,
    )
    assert [span.page_number for span in cross_page[0].source_spans] == [1, 2]
    assert cross_page[0].source_spans[0].raw_end == len("Cafe\u0301 merah hijau")
    assert cross_page[0].source_spans[0].norm_end == len(first)
    assert recursive[0].content == first
    assert all(chunk.token_count <= 5 and chunk.encoder_token_count <= 7 for chunk in recursive)
    evidence = [
        SourceSpan("a", 0, len(first), 0, len(first) + 1, 1, "page 1"),
        SourceSpan("b", 0, 4, 0, 4, 2, "page 2"),
    ]
    assert evidence_coverage(cross_page, evidence) == "single"
    assert evidence_coverage(recursive, evidence) == "union"
    assert evidence_coverage(recursive[:1], evidence) == "missing"
    assert (
        evidence_coverage(cross_page + cross_page, [replace(evidence[0], parsed_block_id="c")])
        == "missing"
    )


def test_non_recursive_strategy_is_rejected():
    with pytest.raises(ValidationError, match="strategy"):
        ChunkingConfig.model_validate(
            {
                "strategy": "fixed-token",
                "tokenizer_path": "tokenizer.json",
                "max_tokens": 5,
                "encoder_max_tokens": 10,
            }
        )


@pytest.mark.parametrize(("max_tokens", "overlap"), [(0, 0), (1, -1), (5, 5)])
def test_invalid_token_window(max_tokens: int, overlap: int):
    with pytest.raises(ValidationError):
        ChunkingConfig(
            strategy="recursive",
            tokenizer_path=Path("tokenizer.json"),
            max_tokens=max_tokens,
            overlap=overlap,
            encoder_max_tokens=10,
        )


def test_single_token_window_keeps_separator_and_last_character(chunk_tokenizer: Tokenizer):
    parts = [normalize_text_with_spans(text) for text in ("satu", "dua")]
    blocks = [
        SourceBlock(str(i), text, spans, None, "text") for i, (text, spans, _) in enumerate(parts)
    ]
    config = ChunkingConfig(
        strategy="recursive",
        tokenizer_path=Path("tokenizer.json"),
        max_tokens=1,
        encoder_max_tokens=3,
    )
    chunks = split_document(blocks, config, chunk_tokenizer)
    assert "".join(chunk.content for chunk in chunks) == "satu\n\ndua"


def test_recursive_prefers_paragraph_inside_block(chunk_tokenizer: Tokenizer):
    content = "merah hijau biru\n\nungu abu putih hitam coklat"
    config = ChunkingConfig(
        strategy="recursive",
        tokenizer_path=Path("tokenizer.json"),
        max_tokens=5,
        encoder_max_tokens=7,
    )
    block = SourceBlock(
        "block",
        content,
        normalize_text_with_spans(content)[1],
        None,
        "synthetic block",
    )
    assert split_document([block], config, chunk_tokenizer)[0].content == "merah hijau biru"


@pytest.mark.integration
def test_chunk_cli_uses_stored_versions_with_atomic_retry(
    chunk_tokenizer,
    tmp_path,
    migrated_db_engine,
    db_session,
    alembic_test_config,
    monkeypatch,
):
    engine = migrated_db_engine
    chunk_tokenizer.enable_padding(length=128)
    chunk_tokenizer.enable_truncation(max_length=3)
    chunk_tokenizer.save(str(tmp_path / "tokenizer.json"))
    configs = []
    versions = []
    for dataset_id in ("chunk_a", "chunk_b"):
        source = tmp_path / dataset_id
        source.mkdir()
        (source / "guide.txt").write_text(
            "Verifikasi prosedur loket dan tanda terima pelanggan.\n"
            "Kirim hasil pemeriksaan dalam empat hari kerja.",
            encoding="utf-8",
        )
        config = DatasetPipelineConfig.model_validate(
            {
                "dataset": {"id": dataset_id, "name": dataset_id},
                "source": {"type": "local", "path": source},
                "ingestion": {"allowed_extensions": [".txt"]},
                "storage": {"raw_path": tmp_path / f"{dataset_id}_raw"},
                "parsing": {"image_mode": "none"},
                "chunking": {
                    "tokenizer_path": tmp_path / "tokenizer.json",
                    "max_tokens": 7,
                    "overlap": 2,
                    "encoder_max_tokens": 10,
                    "document_prefix": "passage: ",
                },
            }
        )
        assert IngestionPipeline(config, engine).sync_folder(dataset_id).new == 1
        report = preparation.PreparationPipeline(config, engine).prepare_dataset(dataset_id)
        assert report.passed == 1
        configs.append(config)
        versions.append(report.items[0].version_id)

    # Exercise both directions after M3 data is present.
    command.downgrade(alembic_test_config, "0003_parsing_norm_schema")
    command.upgrade(alembic_test_config, "head")
    assert db_session.scalar(select(func.count(ParsedDocument.parsed_document_id))) == 2
    db_session.rollback()

    def no_parse(*args, **kwargs):
        pytest.fail("Existing prepared text should not be parsed again")

    monkeypatch.setattr(preparation, "parse_document", no_parse)
    monkeypatch.setattr(
        cli, "_load_database_settings", lambda: type("Settings", (), {"log_level": "INFO"})()
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: engine)
    config = configs[0]
    config_path = tmp_path / "chunk.yaml"
    config_path.write_text(yaml.safe_dump(config.model_dump(mode="json")), encoding="utf-8")
    runner = CliRunner()
    args = ["chunk", "-c", str(config_path), "--version-id", str(versions[0])]
    first = runner.invoke(cli.app, args)
    assert first.exit_code == 0, first.output
    created = json.loads(first.stdout)
    assert created["created"] == 1
    stored_chunks = db_session.scalars(select(Chunk).order_by(Chunk.chunk_index)).all()
    assert [str(row.chunk_id) for row in stored_chunks] == created["items"][0]["chunk_ids"]
    assert all(row.version_id == versions[0] and row.source_spans for row in stored_chunks)
    assert all(row.encoder_token_count <= 10 for row in stored_chunks)
    assert created["configuration"]["strategy"] == "recursive"
    db_session.rollback()
    retry = runner.invoke(cli.app, args)
    assert retry.exit_code == 0, retry.output
    reused = json.loads(retry.stdout)
    assert reused["reused"] == 1
    assert reused["items"][0]["chunk_ids"] == created["items"][0]["chunk_ids"]
    assert chunk_dataset(config, engine, version_id=versions[1])["ineligible"] == 1

    options = config.chunking
    assert options is not None
    config.chunking = options.model_copy(update={"overlap": 3})
    with engine.begin() as connection:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('prepare:chunk_a', 0))")
        )
        assert chunk_dataset(config, engine)["failed"] == 1

    def fail_chunk_write(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO chunks "):
            raise IntegrityError(statement, parameters, RuntimeError("synthetic failure"))

    event.listen(engine, "before_cursor_execute", fail_chunk_write)
    try:
        assert chunk_dataset(config, engine)["failed"] == 1
        assert db_session.scalar(select(func.count(ChunkSet.chunk_set_id))) == 1
        db_session.rollback()
    finally:
        event.remove(engine, "before_cursor_execute", fail_chunk_write)
    updated = chunk_dataset(config, engine)
    assert updated["created"] == 1
    assert updated["items"][0]["chunk_set_id"] != created["items"][0]["chunk_set_id"]

    # A newer, unprepared version must not allow an old PASS to be reused.
    (config.source.path / "guide.txt").write_text("Revisi panduan loket.", encoding="utf-8")
    assert IngestionPipeline(config, engine).sync_folder("chunk_a").modified == 1
    assert chunk_dataset(config, engine, version_id=versions[0])["ineligible"] == 1
    assert chunk_dataset(config, engine)["ineligible"] == 1
