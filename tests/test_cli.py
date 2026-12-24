"""Unit tests for the Typer CLI foundation."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from docling.datamodel.base_models import ApiImageRequestResult, VlmStopReason
from docx import Document
from PIL import Image, ImageDraw
from typer.testing import CliRunner

from rag import cli
from rag.cli import app
from rag.core.config import DatasetPipelineConfig, Settings
from rag.parsing.schemas import (
    ImageProcessingMode,
    ParseStatus,
    PreparationItemResult,
    PreparationReport,
    QualityDecision,
)

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "validate-config" in result.output
    assert "db-check" in result.output
    assert "ingest" in result.output
    assert "prepare" in result.output
    assert "revalidate" in result.output


def test_cli_validate_config_generic_succeeds_without_db(
    monkeypatch: pytest.MonkeyPatch,
    project_root: Path,
) -> None:
    for env_var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(env_var, raising=False)

    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    result = runner.invoke(app, ["validate-config", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "generic" in result.output
    assert str((project_root / "data" / "sources" / "generic").resolve()) in result.output
    assert str((project_root / "data" / "raw" / "generic").resolve()) in result.output


def test_cli_validate_config_invalid_file_fails(
    write_yaml: Callable[[str, Any], Path],
) -> None:
    bad_config = write_yaml(
        "invalid.yaml",
        {
            "dataset": {"id": "BAD ID", "name": "Bad"},
            "source": {"type": "s3", "path": "data/sources/bad"},
            "ingestion": {"allowed_extensions": [".pdf"]},
            "storage": {"raw_path": "data/raw/bad"},
        },
    )

    result = runner.invoke(app, ["validate-config", "--config", str(bad_config)])

    assert result.exit_code != 0
    assert "Configuration validation failed" in result.output


def test_cli_validate_config_missing_file_fails(tmp_path: Path) -> None:
    missing_path = tmp_path / "does_not_exist.yaml"

    result = runner.invoke(app, ["validate-config", "--config", str(missing_path)])

    assert result.exit_code != 0
    assert "Configuration validation failed" in result.output


def test_cli_ingest_requires_database_settings(
    project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    monkeypatch.chdir(tmp_path)
    for env_var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(env_var, raising=False)

    result = runner.invoke(app, ["ingest", "--config", str(config_path)])

    assert result.exit_code != 0
    assert "Database configuration is invalid or incomplete" in result.output


def test_cli_ingest_rejects_invalid_config(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.yaml"

    result = runner.invoke(app, ["ingest", "--config", str(missing_path)])

    assert result.exit_code != 0
    assert "Configuration validation failed" in result.output


def test_cli_db_check_reports_missing_settings_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    for env_var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(env_var, raising=False)

    result = runner.invoke(app, ["db-check"])

    assert result.exit_code != 0
    assert "Database configuration is invalid or incomplete" in result.output


def test_cli_prepare_rejects_invalid_config(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.yaml"

    result = runner.invoke(app, ["prepare", "--config", str(missing_path)])

    assert result.exit_code != 0
    assert "Configuration validation failed" in result.output


def test_cli_prepare_requires_database_settings(
    project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    monkeypatch.chdir(tmp_path)
    for env_var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(env_var, raising=False)

    result = runner.invoke(app, ["prepare", "--config", str(config_path)])

    assert result.exit_code != 0
    assert "Database configuration is invalid or incomplete" in result.output


def test_cli_prepare_overrides_image_mode_and_prints_json(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    target_version_id = uuid4()
    captured: dict[str, Any] = {}

    class StubEngine:
        disposed = False

        def dispose(self) -> None:
            self.disposed = True

    engine = StubEngine()

    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            captured["image_mode"] = config.parsing.image_mode
            captured["dataset_id"] = config.dataset.id
            captured["engine"] = db_engine

        def prepare_dataset(
            self, dataset_id: str, *, version_id: UUID | None = None
        ) -> PreparationReport:
            captured["called_dataset_id"] = dataset_id
            captured["called_version_id"] = version_id
            return PreparationReport(
                dataset_id=dataset_id,
                parser_name="docling-slim",
                parser_version="2.0.0",
                parser_config_hash="a" * 64,
                normalization_version="norm-v1",
                processed=1,
                passed=1,
            )

    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: engine)
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", StubPreparationPipeline)

    result = runner.invoke(
        app,
        [
            "prepare",
            "--config",
            str(config_path),
            "--version-id",
            str(target_version_id),
            "--image-mode",
            "none",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["image_mode"] == ImageProcessingMode.NONE
    assert captured["called_dataset_id"] == "generic"
    assert captured["called_version_id"] == target_version_id
    assert engine.disposed
    report = PreparationReport.model_validate_json(result.stdout)
    assert (report.dataset_id, report.processed, report.passed, report.failed) == (
        "generic",
        1,
        1,
        0,
    )


def test_cli_prepare_exits_nonzero_when_report_has_failures(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"

    class StubEngine:
        def dispose(self) -> None:
            return None

    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            self.config = config

        def prepare_dataset(
            self, dataset_id: str, *, version_id: UUID | None = None
        ) -> PreparationReport:
            return PreparationReport(
                dataset_id=dataset_id,
                parser_name="docling-slim",
                parser_version="2.0.0",
                parser_config_hash="a" * 64,
                normalization_version="norm-v1",
                processed=1,
                failed=1,
            )

    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: StubEngine())
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", StubPreparationPipeline)

    result = runner.invoke(app, ["prepare", "-c", str(config_path)])

    assert result.exit_code == 1
    report = PreparationReport.model_validate_json(result.stdout)
    assert report.failed == 1


@pytest.mark.parametrize(
    ("decision", "expected_exit"),
    [
        (QualityDecision.PASS, 0),
        (QualityDecision.REVIEW, 0),
        (QualityDecision.FAILED, 1),
    ],
)
def test_cli_revalidate_invokes_pipeline_and_prints_json(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    decision: QualityDecision,
    expected_exit: int,
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    version_id = uuid4()
    document_id = uuid4()
    captured: dict[str, Any] = {}

    class StubEngine:
        disposed = False

        def dispose(self) -> None:
            self.disposed = True

    engine = StubEngine()

    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            self.config = config

        def revalidate_version(
            self,
            dataset_id: str,
            target_version_id: UUID,
            *,
            reason: str,
            approve_review: bool = False,
        ) -> PreparationItemResult:
            captured.update(
                dataset_id=dataset_id,
                version_id=target_version_id,
                reason=reason,
                approve_review=approve_review,
            )
            return PreparationItemResult(
                version_id=target_version_id,
                document_id=document_id,
                source_id="guide.txt",
                parse_status=ParseStatus.SUCCESS,
                quality_decision=decision,
                block_count=2,
            )

    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: engine)
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", StubPreparationPipeline)

    result = runner.invoke(
        app,
        [
            "revalidate",
            "-c",
            str(config_path),
            "--version-id",
            str(version_id),
            "--reason",
            "Verified manually",
            "--approve-review",
        ],
    )

    assert result.exit_code == expected_exit, result.output
    assert captured == {
        "dataset_id": "generic",
        "version_id": version_id,
        "reason": "Verified manually",
        "approve_review": True,
    }
    assert engine.disposed
    item = PreparationItemResult.model_validate_json(result.stdout)
    assert item.version_id == version_id
    assert item.quality_decision == decision


def test_cli_revalidate_surfaces_pipeline_value_error(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"

    class StubEngine:
        def dispose(self) -> None:
            return None

    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            self.config = config

        def revalidate_version(
            self,
            dataset_id: str,
            target_version_id: UUID,
            *,
            reason: str,
            approve_review: bool = False,
        ) -> PreparationItemResult:
            raise ValueError("Cannot approve a FAILED document.")

    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: StubEngine())
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", StubPreparationPipeline)

    result = runner.invoke(
        app,
        [
            "revalidate",
            "-c",
            str(config_path),
            "--version-id",
            str(uuid4()),
            "--reason",
            "Attempt override",
            "--approve-review",
        ],
    )

    assert result.exit_code == 1
    assert "Revalidation failed: Cannot approve a FAILED document." in result.output


def test_cli_revalidate_overrides_image_mode(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    version_id = uuid4()
    document_id = uuid4()
    captured: dict[str, Any] = {}

    class StubEngine:
        disposed = False

        def dispose(self) -> None:
            self.disposed = True

    engine = StubEngine()

    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            captured["image_mode"] = config.parsing.image_mode

        def revalidate_version(
            self,
            dataset_id: str,
            target_version_id: UUID,
            *,
            reason: str,
            approve_review: bool = False,
        ) -> PreparationItemResult:
            return PreparationItemResult(
                version_id=target_version_id,
                document_id=document_id,
                source_id="diagram.md",
                parse_status=ParseStatus.SUCCESS,
                quality_decision=QualityDecision.PASS,
                block_count=1,
            )

    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(postgres_db="test", postgres_user="test", postgres_password="synthetic"),
    )
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: engine)
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", StubPreparationPipeline)

    result = runner.invoke(
        app,
        [
            "revalidate",
            "-c",
            str(config_path),
            "--version-id",
            str(version_id),
            "--reason",
            "Verified with image mode override",
            "--image-mode",
            "none",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["image_mode"] == ImageProcessingMode.NONE
    assert engine.disposed


def _clear_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "VLM_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def _picture_docx(path: Path) -> Path:
    image = Image.new("RGB", (320, 140), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 150, 70), outline="black", fill="gray")
    draw.line((0, 0, 320, 140), fill="black", width=3)
    png = BytesIO()
    image.save(png, format="PNG")
    png.seek(0)
    doc = Document()
    doc.add_heading("Panduan Login", 1)
    doc.add_paragraph("Langkah pertama membuka aplikasi dan mengisi kolom pengguna.")
    doc.add_picture(png)
    doc.add_paragraph("Langkah terakhir menekan tombol simpan.")
    doc.save(path)
    return path


class _FakeVlm:
    def __init__(self, text: str = "Layar LOGIN dengan tombol SIMPAN") -> None:
        self.text, self.calls = text, []

    def __call__(self, **kwargs: Any) -> ApiImageRequestResult:
        self.calls.append(kwargs)
        return ApiImageRequestResult(
            text=self.text, num_tokens=9, stop_reason=VlmStopReason.END_OF_SEQUENCE
        )


def test_cli_help_lists_parse_and_vlm_options() -> None:
    assert "parse" in runner.invoke(app, ["--help"]).output
    for command in ("parse", "prepare", "revalidate"):
        output = runner.invoke(app, [command, "--help"], terminal_width=200).output
        for option in ("--vlm-model", "--vlm-url", "--allow-remote", "--no-allow-rem"):
            assert option in output, (command, option)
    parse_help = runner.invoke(app, ["parse", "--help"], terminal_width=200).output
    assert "--no-cache" in parse_help and "--out" in parse_help and "--image-mode" in parse_help


def test_cli_import_stays_light_and_avoids_docling() -> None:
    code = "import sys, rag.cli; assert 'docling' not in sys.modules and 'torch' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_cli_parse_text_without_database_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    source = tmp_path / "catatan.txt"
    source.write_text("Kode AB-12 berlaku selama empat belas hari kalender.\n", encoding="utf-8")
    out = tmp_path / "preview"

    result = runner.invoke(app, ["parse", str(source), "--out", str(out), "--image-mode", "none"])

    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["parse_status"] == "SUCCESS" and summary["block_count"] == 1
    assert summary["quality_decision"] in {"PASS", "REVIEW"}
    assert "AB-12" not in result.stdout
    assert "AB-12" in (out / "hasil.md").read_text(encoding="utf-8")
    payload = json.loads((out / "hasil.json").read_text(encoding="utf-8"))
    assert set(payload) == {"parsed_document", "normalized_blocks", "quality"}
    assert payload["parsed_document"]["blocks"][0]["raw_text"].startswith("Kode AB-12")
    assert payload["quality"]["decision"] == summary["quality_decision"]
    assert not (out / "cache").exists()


def test_cli_parse_default_output_dir_is_data_parsed_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    source = tmp_path / "catatan.md"
    source.write_text("# Judul\n\nIsi paragraf dokumen uji yang cukup panjang.\n", encoding="utf-8")

    result = runner.invoke(app, ["parse", str(source), "--image-mode", "none"])

    assert result.exit_code == 0, result.output
    markdown = (tmp_path / "data" / "parsed" / "preview" / "hasil.md").read_text(encoding="utf-8")
    assert markdown.startswith("## Judul")


def test_cli_parse_vlm_extracts_images_and_resumes_from_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    secret = "cli-canary-key-9917"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    fake = _FakeVlm()
    monkeypatch.setattr("rag.parsing.parser.api_image_request", fake)
    source = _picture_docx(tmp_path / "manual.docx")
    out = tmp_path / "preview"
    args = ["parse", str(source), "-o", str(out), "--allow-remote"]

    first = runner.invoke(app, args)
    second = runner.invoke(app, args)

    assert first.exit_code == 0 and second.exit_code == 0, first.output + second.output
    one, two = json.loads(first.stdout), json.loads(second.stdout)
    assert one["image_mode"] == two["image_mode"] == "vlm"
    assert (one["vlm_extracted"], one["vlm_cached"]) == (1, 0)
    assert (two["vlm_extracted"], two["vlm_cached"]) == (1, 1)
    assert len(fake.calls) == 1
    assert fake.calls[0]["headers"] == {"Authorization": f"Bearer {secret}"}
    markdown = (out / "hasil.md").read_text(encoding="utf-8")
    assert "## Panduan Login" in markdown
    assert "> Layar LOGIN dengan tombol SIMPAN" in markdown
    assert "status=vlm_extracted" in markdown
    for artifact in (*out.rglob("*"),):
        if artifact.is_file():
            assert secret not in artifact.read_text(encoding="utf-8")
    assert secret not in first.output + second.output

    uncached = runner.invoke(app, [*args, "--no-cache"])
    assert uncached.exit_code == 0, uncached.output
    assert len(fake.calls) == 2
    assert json.loads(uncached.stdout)["vlm_cached"] == 0


def test_cli_parse_vlm_requires_remote_approval_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    fake = _FakeVlm()
    monkeypatch.setattr("rag.parsing.parser.api_image_request", fake)
    source = _picture_docx(tmp_path / "manual.docx")
    base = ["parse", str(source), "-o", str(tmp_path / "out")]

    denied = runner.invoke(app, base)
    assert denied.exit_code == 1
    assert "enable_remote_services" in denied.output

    monkeypatch.delenv("VLM_API_KEY", raising=False)
    keyless = runner.invoke(app, [*base, "--allow-remote"])
    assert keyless.exit_code == 1
    assert "VLM_API_KEY" in keyless.output
    assert not fake.calls
    assert not (tmp_path / "out" / "hasil.md").exists()


def test_cli_parse_vlm_loopback_needs_neither_key_nor_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    fake = _FakeVlm()
    monkeypatch.setattr("rag.parsing.parser.api_image_request", fake)
    source = _picture_docx(tmp_path / "manual.docx")

    result = runner.invoke(
        app,
        [
            "parse",
            str(source),
            "-o",
            str(tmp_path / "out"),
            "--image-mode",
            "vlm",
            "--vlm-url",
            "http://127.0.0.1:11434/v1/chat/completions",
            "--vlm-model",
            "gemma-local",
        ],
    )

    assert result.exit_code == 0, result.output
    assert fake.calls[0]["headers"] is None
    assert fake.calls[0]["model"] == "gemma-local"
    assert fake.calls[0]["url"].host == "127.0.0.1"


def test_cli_parse_rejects_bad_input_without_echoing_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    source = tmp_path / "doc.txt"
    source.write_text("Isi dokumen.\n", encoding="utf-8")

    missing = runner.invoke(app, ["parse", str(tmp_path / "missing.txt")])
    assert missing.exit_code == 1 and "not found" in missing.output

    bad_url = runner.invoke(
        app,
        ["parse", str(source), "--image-mode", "vlm", "--vlm-url", "https://h.test/v1?key=SEKRET"],
    )
    assert bad_url.exit_code == 1
    assert "Invalid parsing options" in bad_url.output
    assert "SEKRET" not in bad_url.output


def test_cli_parse_exits_nonzero_when_document_cannot_be_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch, tmp_path)
    source = tmp_path / "broken.docx"
    source.write_bytes(b"not a zip")
    out = tmp_path / "out"

    result = runner.invoke(app, ["parse", str(source), "-o", str(out), "--image-mode", "none"])

    assert result.exit_code == 1
    summary = json.loads(result.stdout)
    assert summary["parse_status"] == "FAILED" and summary["quality_decision"] == "FAILED"
    assert json.loads((out / "hasil.json").read_text(encoding="utf-8"))["quality"]["decision"] == (
        "FAILED"
    )


def _vlm_settings(**kwargs: Any) -> Settings:
    return Settings(
        _env_file=None,
        postgres_db="test",
        postgres_user="test",
        postgres_password="synthetic",
        **kwargs,
    )  # type: ignore[call-arg]


def _stub_pipeline(captured: dict[str, Any]) -> type:
    class StubPreparationPipeline:
        def __init__(
            self, config: DatasetPipelineConfig, db_engine: Any, vlm_api_key: Any = None
        ) -> None:
            captured["parsing"] = config.parsing
            captured["vlm_api_key"] = vlm_api_key

        def prepare_dataset(
            self, dataset_id: str, *, version_id: UUID | None = None
        ) -> PreparationReport:
            return PreparationReport(
                dataset_id=dataset_id,
                parser_name="docling-slim",
                parser_version="2.0.0",
                parser_config_hash="a" * 64,
                normalization_version="norm-v1",
            )

        def revalidate_version(
            self, dataset_id: str, version_id: UUID, *, reason: str, approve_review: bool = False
        ) -> PreparationItemResult:
            return PreparationItemResult(
                version_id=version_id,
                document_id=uuid4(),
                source_id="a.txt",
                parse_status=ParseStatus.SUCCESS,
                quality_decision=QualityDecision.PASS,
            )

    return StubPreparationPipeline


@pytest.mark.parametrize("command", ["prepare", "revalidate"])
def test_cli_db_commands_apply_vlm_overrides_and_forward_key(
    project_root: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    captured: dict[str, Any] = {}
    secret = "db-cmd-canary-key"

    class StubEngine:
        def dispose(self) -> None:
            return None

    monkeypatch.setattr(cli, "get_settings", lambda: _vlm_settings(vlm_api_key=secret))
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: StubEngine())
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", _stub_pipeline(captured))
    args = [
        command,
        "-c",
        str(project_root / "configs" / "datasets" / "generic.yaml"),
        "--image-mode",
        "vlm",
        "--vlm-model",
        "google/gemma-4-26b-a4b-it:free",
        "--vlm-url",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "--allow-remote",
    ]
    if command == "revalidate":
        args += ["--version-id", str(uuid4()), "--reason", "vlm check"]

    result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    parsing = captured["parsing"]
    assert parsing.image_mode == ImageProcessingMode.VLM
    assert parsing.vlm_model == "google/gemma-4-26b-a4b-it:free"
    assert parsing.vlm_api_url.startswith("https://generativelanguage.googleapis.com/")
    assert parsing.enable_remote_services is True
    assert captured["vlm_api_key"].get_secret_value() == secret
    assert secret not in result.output


@pytest.mark.parametrize("command", ["prepare", "revalidate"])
def test_cli_db_commands_leave_config_untouched_without_flags_and_reject_bad_url(
    project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _clear_env(monkeypatch, tmp_path)
    captured: dict[str, Any] = {}

    class StubEngine:
        def dispose(self) -> None:
            return None

    monkeypatch.setattr(cli, "get_settings", lambda: _vlm_settings())
    monkeypatch.setattr(cli, "create_db_engine", lambda **kwargs: StubEngine())
    monkeypatch.setattr("rag.parsing.pipeline.PreparationPipeline", _stub_pipeline(captured))
    base = [command, "-c", str(project_root / "configs" / "datasets" / "generic.yaml")]
    if command == "revalidate":
        base += ["--version-id", str(uuid4()), "--reason", "plain"]

    plain = runner.invoke(app, base)
    assert plain.exit_code == 0, plain.output
    assert captured["vlm_api_key"] is None
    assert captured["parsing"].image_mode == ImageProcessingMode.VLM
    assert captured["parsing"].enable_remote_services is False

    off = runner.invoke(app, [*base, "--no-allow-remote"])
    assert off.exit_code == 0 and captured["parsing"].enable_remote_services is False

    bad = runner.invoke(app, [*base, "--vlm-url", "https://u:pw@host.test/v1"])
    assert bad.exit_code == 1
    assert "Invalid parsing options" in bad.output and "pw@" not in bad.output
