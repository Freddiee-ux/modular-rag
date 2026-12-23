"""Unit tests for infrastructure settings, YAML dataset configs, and logging."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from rag.core.config import (
    DatasetPipelineConfig,
    Settings,
    load_dataset_config,
    validate_dataset_paths,
)
from rag.core.logging import configure_logging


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


def test_configure_logging_avoids_duplicate_handlers() -> None:
    root_logger = configure_logging("INFO")
    count_after_first = len(root_logger.handlers)

    configure_logging("DEBUG")
    assert len(root_logger.handlers) == count_after_first
    assert root_logger.level == logging.DEBUG
