"""Unit tests for infrastructure settings, YAML dataset configs, and logging."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from rag.core.config import (
    DatasetPipelineConfig,
    NormalizationConfig,
    ParsingConfig,
    Settings,
    VlmSettings,
    get_vlm_settings,
    load_dataset_config,
    validate_dataset_paths,
)
from rag.core.logging import clamp_third_party_loggers, configure_logging
from rag.parsing.schemas import ImageProcessingMode


def _valid_dataset_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "dataset": {
            "id": "sample_docs",
            "name": "Sample Documents",
        },
        "source": {
            "type": "local",
            "path": "data/sources/sample_docs",
            "recursive": True,
        },
        "ingestion": {
            "allowed_extensions": [".pdf", ".txt"],
            "hash_algorithm": "sha256",
            "detect_changes": True,
            "detect_deletions": True,
        },
        "storage": {
            "raw_path": "data/raw/sample_docs",
        },
    }
    for key, value in overrides.items():
        payload[key] = value
    return payload


def test_load_valid_generic_config(project_root: Path) -> None:
    config = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")

    assert config.dataset.id == "generic"
    assert config.dataset.name == "General Documents"
    assert config.source.type == "local"
    assert config.source.recursive is True
    assert config.source.path == (project_root / "data" / "sources" / "generic").resolve()
    assert config.storage.raw_path == (project_root / "data" / "raw" / "generic").resolve()
    assert config.ingestion.allowed_extensions == [".pdf", ".txt"]
    assert config.ingestion.hash_algorithm == "sha256"


def test_load_valid_joss_config(project_root: Path) -> None:
    config = load_dataset_config(project_root / "configs" / "datasets" / "joss.yaml")

    assert config.dataset.id == "joss"
    assert config.dataset.name == "Dokumentasi dan Tiket JOSS"
    assert config.ingestion.allowed_extensions == [".md", ".docx"]
    assert config.source.path == (project_root / "data" / "sources" / "joss").resolve()
    assert config.storage.raw_path == (project_root / "data" / "raw" / "joss").resolve()
    assert config.parsing == ParsingConfig()
    assert config.normalization == NormalizationConfig()


@pytest.mark.parametrize("missing_section", ["dataset", "source", "ingestion", "storage"])
def test_missing_required_section_fails(
    write_yaml: Callable[[str, Any], Path],
    missing_section: str,
) -> None:
    payload = _valid_dataset_payload()
    payload.pop(missing_section)
    config_path = write_yaml("missing_section.yaml", payload)

    with pytest.raises(ValidationError):
        load_dataset_config(config_path)


@pytest.mark.parametrize(
    "invalid_id",
    ["", "JOSS", "my dataset", "-leading-hyphen", "invalid/slash", "bad.dot"],
)
def test_invalid_dataset_identifier_fails(
    write_yaml: Callable[[str, Any], Path],
    invalid_id: str,
) -> None:
    payload = _valid_dataset_payload()
    payload["dataset"]["id"] = invalid_id
    config_path = write_yaml("invalid_id.yaml", payload)

    with pytest.raises(ValidationError):
        load_dataset_config(config_path)


def test_unsupported_source_type_fails(write_yaml: Callable[[str, Any], Path]) -> None:
    payload = _valid_dataset_payload()
    payload["source"]["type"] = "s3"
    config_path = write_yaml("unsupported_source.yaml", payload)

    with pytest.raises(ValidationError):
        load_dataset_config(config_path)


def test_invalid_hash_algorithm_fails(write_yaml: Callable[[str, Any], Path]) -> None:
    payload = _valid_dataset_payload()
    payload["ingestion"]["hash_algorithm"] = "md5"
    config_path = write_yaml("invalid_hash.yaml", payload)

    with pytest.raises(ValidationError):
        load_dataset_config(config_path)


def test_unknown_configuration_fields_are_rejected(
    write_yaml: Callable[[str, Any], Path],
) -> None:
    top_level_extra = _valid_dataset_payload(unexpected_section={"flag": True})
    top_level_path = write_yaml("extra_top.yaml", top_level_extra)
    with pytest.raises(ValidationError):
        load_dataset_config(top_level_path)

    nested_extra = _valid_dataset_payload()
    nested_extra["ingestion"]["unknown_option"] = 123
    nested_path = write_yaml("extra_nested.yaml", nested_extra)
    with pytest.raises(ValidationError):
        load_dataset_config(nested_path)


def test_file_extension_normalization(write_yaml: Callable[[str, Any], Path]) -> None:
    payload = _valid_dataset_payload()
    payload["ingestion"]["allowed_extensions"] = ["PDF", " .Txt ", ".pdf", "md"]
    config_path = write_yaml("extensions.yaml", payload)

    config = load_dataset_config(config_path)
    assert config.ingestion.allowed_extensions == [".pdf", ".txt", ".md"]


def test_relative_path_resolution_against_project_root(
    write_yaml: Callable[[str, Any], Path],
    tmp_path: Path,
) -> None:
    custom_root = tmp_path / "workspace"
    custom_root.mkdir()
    payload = _valid_dataset_payload()
    config_path = write_yaml("relative.yaml", payload)

    config = load_dataset_config(config_path, project_root=custom_root)

    assert config.source.path == (custom_root / "data" / "sources" / "sample_docs").resolve()
    assert config.storage.raw_path == (custom_root / "data" / "raw" / "sample_docs").resolve()


@pytest.mark.parametrize(
    ("source_path", "raw_path"),
    [
        ("data/shared", "data/shared"),
        ("data/shared", "data/shared/raw"),
        ("data/shared/source", "data/shared"),
    ],
)
def test_overlapping_source_and_storage_directories_rejected(
    write_yaml: Callable[[str, Any], Path],
    source_path: str,
    raw_path: str,
) -> None:
    payload = _valid_dataset_payload()
    payload["source"]["path"] = source_path
    payload["storage"]["raw_path"] = raw_path
    config_path = write_yaml("overlapping.yaml", payload)

    with pytest.raises(ValidationError, match="must not be identical or nested"):
        load_dataset_config(config_path)


def test_raw_directory_cannot_overlap_another_dataset_source(
    project_root: Path,
) -> None:
    generic = load_dataset_config(project_root / "configs/datasets/generic.yaml")
    joss = load_dataset_config(project_root / "configs/datasets/joss.yaml")
    validate_dataset_paths([generic, joss])
    joss.storage.raw_path = generic.source.path / "managed"
    with pytest.raises(ValueError, match="Dataset paths overlap"):
        validate_dataset_paths([generic, joss])


def test_settings_constructs_safe_url_and_hides_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_DB", "modular_rag")
    monkeypatch.setenv("POSTGRES_USER", "rag_user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "super-secret-value")
    monkeypatch.setenv("POSTGRES_HOST", "localhost")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.log_level == "DEBUG"
    assert settings.database_url.drivername == "postgresql+psycopg"
    assert "super-secret-value" not in settings.safe_database_url
    assert "super-secret-value" not in repr(settings)


def test_dataset_config_validation_works_without_db_env_vars(
    monkeypatch: pytest.MonkeyPatch,
    project_root: Path,
) -> None:
    for env_var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(env_var, raising=False)

    config = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")
    assert isinstance(config, DatasetPipelineConfig)


def test_configure_logging_avoids_duplicate_handlers(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    root_logger = configure_logging("INFO")
    count_after_first = len(root_logger.handlers)

    configure_logging("DEBUG")
    assert len(root_logger.handlers) == count_after_first
    assert root_logger.level == logging.DEBUG
    for name in (
        "docling",
        "docling_core",
        "docling_parse",
        "rapidocr",
        "huggingface_hub",
        "PIL",
    ):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


def test_core_config_import_does_not_load_parsing() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, rag.core.config; assert 'rag.parsing' not in sys.modules",
        ],
        check=True,
    )


def test_legacy_dataset_configs_and_snapshots_populate_parsing_and_normalization_defaults(
    project_root: Path,
) -> None:
    generic = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")

    assert generic.parsing == ParsingConfig()
    assert generic.parsing.image_mode == ImageProcessingMode.VLM
    assert generic.parsing.vlm_model == "google/gemma-4-31b-it"
    assert generic.parsing.ocr_languages == ["en"]
    assert generic.parsing.num_threads == 8
    assert generic.parsing.images_scale == 1.0
    assert generic.parsing.max_ocr_image_pixels == 2_500_000
    assert generic.parsing.min_ocr_image_edge == 32
    assert generic.parsing.enable_remote_services is False
    assert generic.normalization == NormalizationConfig()
    assert generic.normalization.rule_version == "norm-v1"
    assert generic.normalization.min_non_whitespace_chars == 20
    assert generic.normalization.max_corrupt_char_ratio == 0.02
    assert generic.normalization.max_duplicate_block_ratio == 0.6
    assert generic.normalization.review_on_unextracted_visuals is False

    legacy_snapshot = _valid_dataset_payload()
    validated = DatasetPipelineConfig.model_validate(
        legacy_snapshot,
        context={"project_root": project_root},
    )
    assert validated.parsing == ParsingConfig()
    assert validated.normalization == NormalizationConfig()


def test_dataset_yaml_accepts_explicit_parsing_and_normalization_sections(
    write_yaml: Callable[[str, Any], Path],
    tmp_path: Path,
) -> None:
    payload = _valid_dataset_payload(
        parsing={
            "image_mode": "none",
            "artifacts_path": "models",
            "ocr_languages": ["EN", " id ", "en"],
            "num_threads": 4,
            "images_scale": 2.0,
            "max_ocr_image_pixels": 1_000_000,
            "min_ocr_image_edge": 64,
            "enable_remote_services": True,
        },
        normalization={
            "rule_version": " norm-v2 ",
            "min_non_whitespace_chars": 50,
            "max_corrupt_char_ratio": 0.05,
            "max_duplicate_block_ratio": 0.4,
            "review_on_unextracted_visuals": True,
        },
    )
    config_path = write_yaml("with_m3.yaml", payload)

    config = load_dataset_config(config_path, project_root=tmp_path)
    assert config.parsing.image_mode == ImageProcessingMode.NONE
    assert config.parsing.artifacts_path == tmp_path / "models"
    assert config.parsing.model_dump(mode="json")["artifacts_path"] == str(tmp_path / "models")
    assert config.parsing.ocr_languages == ["en", "id"]
    assert config.parsing.num_threads == 4
    assert config.parsing.images_scale == 2.0
    assert config.parsing.max_ocr_image_pixels == 1_000_000
    assert config.parsing.min_ocr_image_edge == 64
    assert config.parsing.enable_remote_services is True
    assert config.normalization.rule_version == "norm-v2"
    assert config.normalization.min_non_whitespace_chars == 50
    assert config.normalization.max_corrupt_char_ratio == 0.05
    assert config.normalization.max_duplicate_block_ratio == 0.4
    assert config.normalization.review_on_unextracted_visuals is True


def test_parsing_config_hash_is_deterministic_and_sensitive_to_changes() -> None:
    ocr = ParsingConfig(image_mode=ImageProcessingMode.OCR)
    first = ParsingConfig(image_mode=ocr.image_mode, ocr_languages=["EN", " id ", "en"])
    second = ParsingConfig(image_mode=ocr.image_mode, ocr_languages=["en", "id"])
    changed = ParsingConfig(image_mode=ocr.image_mode, ocr_languages=["en", "id"], images_scale=1.5)

    expected_hash = "e3495004ae7f65c8ed4de783cdfd3edfe2d671725346cfad49770f160b68ec6d"

    assert len(first.config_hash()) == 64
    assert first.config_hash() == second.config_hash() == expected_hash
    assert first.config_hash() != changed.config_hash()
    assert ocr.config_hash() == "28202af0f2aeed24a20fe35dcc83d2ca3c684e21027f93ff9df038bb371da514"
    assert ParsingConfig(image_mode=ImageProcessingMode.NONE).config_hash() == (
        "0ec343dd0aabc2df71cdd2136d2f479aa0c3afa7fe11e38e47d55b409393957b"
    )
    assert (
        ParsingConfig(artifacts_path=Path("models")).config_hash() != ParsingConfig().config_hash()
    )


def test_normalization_hash_covers_all_settings() -> None:
    config = NormalizationConfig()
    payload = json.dumps(config.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    assert config.config_hash() == hashlib.sha256(payload.encode()).hexdigest()
    for change in (
        {"rule_version": "norm-v2"},
        {"min_non_whitespace_chars": 30},
        {"max_corrupt_char_ratio": 0.1},
        {"max_duplicate_block_ratio": 0.3},
        {"review_on_unextracted_visuals": True},
    ):
        assert NormalizationConfig.model_validate(change).config_hash() != config.config_hash()


@pytest.mark.parametrize(
    "bad_parsing",
    [
        {"image_mode": "tesseract"},
        {"ocr_languages": []},
        {"ocr_languages": ["  "]},
        {"num_threads": 0},
        {"num_threads": 65},
        {"images_scale": 0.0},
        {"images_scale": 4.1},
        {"max_ocr_image_pixels": 9_999},
        {"min_ocr_image_edge": 0},
        {"unknown_key": True},
    ],
)
def test_parsing_config_rejects_invalid_values(bad_parsing: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ParsingConfig.model_validate(bad_parsing)


@pytest.mark.parametrize(
    "bad_normalization",
    [
        {"rule_version": ""},
        {"rule_version": "   "},
        {"min_non_whitespace_chars": 0},
        {"max_corrupt_char_ratio": -0.01},
        {"max_corrupt_char_ratio": 1.01},
        {"max_duplicate_block_ratio": -0.1},
        {"max_duplicate_block_ratio": 1.5},
        {"unknown_key": 1},
    ],
)
def test_normalization_config_rejects_invalid_values(
    bad_normalization: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        NormalizationConfig.model_validate(bad_normalization)


_VLM_ENV_VARS = ("VLM_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY")


def _clear_vlm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _VLM_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("env_name", _VLM_ENV_VARS)
def test_vlm_settings_accept_each_key_alias_as_secret(
    monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    _clear_vlm_env(monkeypatch)
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(env_name, "  canary-key-123  ")

    settings = VlmSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.vlm_api_key is not None
    assert settings.vlm_api_key.get_secret_value() == "canary-key-123"
    assert "canary-key-123" not in repr(settings)
    assert "canary-key-123" not in str(settings.model_dump())


def test_vlm_settings_prefers_vlm_api_key_and_normalizes_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_vlm_env(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-key")
    monkeypatch.setenv("VLM_API_KEY", "primary-key")
    primary = VlmSettings(_env_file=None)  # type: ignore[call-arg]
    assert primary.vlm_api_key is not None
    assert primary.vlm_api_key.get_secret_value() == "primary-key"

    monkeypatch.setenv("VLM_API_KEY", "   ")
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert VlmSettings(_env_file=None).vlm_api_key is None  # type: ignore[call-arg]
    _clear_vlm_env(monkeypatch)
    assert VlmSettings(_env_file=None).vlm_api_key is None  # type: ignore[call-arg]


def test_vlm_settings_read_dotenv_without_database_variables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_vlm_env(monkeypatch)
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text(
        "GEMINI_API_KEY=dotenv-key\nPOSTGRES_HOST=db\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    settings = get_vlm_settings()

    assert settings.vlm_api_key is not None
    assert settings.vlm_api_key.get_secret_value() == "dotenv-key"


def test_settings_load_vlm_api_key_as_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_vlm_env(monkeypatch)
    monkeypatch.setenv("POSTGRES_DB", "modular_rag")
    monkeypatch.setenv("POSTGRES_USER", "rag_user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "db-secret")
    assert Settings(_env_file=None).vlm_api_key is None  # type: ignore[call-arg]

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.vlm_api_key is not None
    assert settings.vlm_api_key.get_secret_value() == "gemini-key"
    assert "gemini-key" not in repr(settings)


_VLM = ImageProcessingMode.VLM


@pytest.mark.parametrize(
    ("config", "key", "message"),
    [
        (ParsingConfig(image_mode=ImageProcessingMode.OCR), None, None),
        (ParsingConfig(image_mode=ImageProcessingMode.NONE), "ignored", None),
        (
            ParsingConfig(image_mode=ImageProcessingMode.OCR, enable_remote_services=True),
            "k",
            "only permitted when image_mode='vlm'",
        ),
        (ParsingConfig(), "k", "requires enable_remote_services=True \\(NFR-03\\)"),
        (ParsingConfig(image_mode=_VLM, enable_remote_services=True), None, "requires VLM_API_KEY"),
        (ParsingConfig(image_mode=_VLM, enable_remote_services=True), "  ", "requires VLM_API_KEY"),
        (ParsingConfig(image_mode=_VLM, enable_remote_services=True), "key", None),
        (ParsingConfig(image_mode=_VLM, enable_remote_services=True), SecretStr("key"), None),
        (
            ParsingConfig(
                image_mode=_VLM, vlm_api_url="http://localhost:11434/v1/chat/completions"
            ),
            None,
            None,
        ),
        (ParsingConfig(image_mode=_VLM, vlm_api_url="http://127.0.0.1:8000/v1/x"), None, None),
        (ParsingConfig(image_mode=_VLM, vlm_api_url="http://[::1]:8000/v1/x"), None, None),
        (
            ParsingConfig(image_mode=_VLM, vlm_api_url="http://localhost.evil.example/v1"),
            None,
            "requires enable_remote_services=True",
        ),
    ],
)
def test_validate_processing_policy(
    config: ParsingConfig, key: SecretStr | str | None, message: str | None
) -> None:
    if message is None:
        config.validate_processing_policy(vlm_api_key=key)
    else:
        with pytest.raises(ValueError, match=message):
            config.validate_processing_policy(vlm_api_key=key)


def test_vlm_fields_do_not_change_ocr_and_none_hashes_but_change_vlm_hash() -> None:
    for mode in (ImageProcessingMode.OCR, ImageProcessingMode.NONE):
        baseline = ParsingConfig(image_mode=mode).config_hash()
        changed = ParsingConfig(
            image_mode=mode,
            vlm_model="other/model",
            vlm_prompt="Other prompt.",
            vlm_max_tokens=2048,
            vlm_max_image_dimension=800,
            vlm_timeout_seconds=5,
            vlm_api_url="http://localhost:9/v1/chat/completions",
        ).config_hash()
        assert baseline == changed
    vlm = ParsingConfig()
    assert vlm.config_hash() != ParsingConfig(image_mode=ImageProcessingMode.OCR).config_hash()
    for change in (
        {"vlm_model": "other/model"},
        {"vlm_prompt": "Other prompt."},
        {"vlm_api_url": "http://localhost:9/v1/chat/completions"},
        {"vlm_timeout_seconds": 5.0},
        {"vlm_max_tokens": 2048},
        {"vlm_max_image_dimension": 800},
    ):
        assert ParsingConfig(image_mode=_VLM, **change).config_hash() != vlm.config_hash()


def test_vlm_defaults_and_serialized_config_hold_no_secrets() -> None:
    config = ParsingConfig(image_mode=_VLM)
    assert config.vlm_api_url == "https://openrouter.ai/api/v1/chat/completions"
    assert config.vlm_model == "google/gemma-4-31b-it"
    assert "[KOSONG]" in config.vlm_prompt and "[tidak terbaca]" in config.vlm_prompt
    assert (config.vlm_timeout_seconds, config.vlm_max_tokens) == (60.0, 1024)
    assert config.vlm_max_image_dimension == 1600
    assert not any("key" in name for name in config.model_dump())


@pytest.mark.parametrize(
    "bad_vlm",
    [
        {"vlm_api_url": ""},
        {"vlm_api_url": "ftp://example.com/v1"},
        {"vlm_api_url": "not a url"},
        {"vlm_api_url": "https:///v1"},
        {"vlm_api_url": "https://user:pw@example.com/v1"},
        {"vlm_api_url": "https://user@example.com/v1"},
        {"vlm_api_url": "https://example.com/v1?key=abc"},
        {"vlm_api_url": "https://example.com/v1?API_KEY=abc"},
        {"vlm_api_url": "https://example.com/v1?a=1&token=abc"},
        {"vlm_model": "   "},
        {"vlm_prompt": ""},
        {"vlm_timeout_seconds": 0},
        {"vlm_timeout_seconds": 300.1},
        {"vlm_max_tokens": 63},
        {"vlm_max_tokens": 8193},
        {"vlm_max_image_dimension": 255},
        {"vlm_max_image_dimension": 4097},
    ],
)
def test_parsing_config_rejects_invalid_vlm_values(bad_vlm: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as excinfo:
        ParsingConfig(**bad_vlm)
    assert "pw@" not in str(excinfo.value)
    assert "abc" not in str(excinfo.value)


def test_clamp_third_party_loggers_silences_http_clients() -> None:
    for name in ("requests", "urllib3", "docling.utils.api_image_request", "docling.utils.utils"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    clamp_third_party_loggers()
    assert logging.getLogger("requests").level == logging.WARNING
    assert logging.getLogger("urllib3").level == logging.WARNING
    assert logging.getLogger("docling.utils.api_image_request").disabled
    assert logging.getLogger("docling.utils.utils").disabled
