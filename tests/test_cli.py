"""Unit tests for the Typer CLI foundation."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from rag.cli import app

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "validate-config" in result.output
    assert "db-check" in result.output
    assert "ingest" in result.output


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
