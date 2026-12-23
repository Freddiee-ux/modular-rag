"""Infrastructure settings and dataset pipeline YAML configuration models."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

_IDENTIFIER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_EXTENSION_PATTERN = re.compile(r"^\.[a-z0-9][a-z0-9._-]*$")


def get_project_root() -> Path:
    """Return the repository root directory containing ``pyproject.toml``."""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return current.parents[3]


class Settings(BaseSettings):
    """Infrastructure settings loaded from environment variables or ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    postgres_db: str = Field(min_length=1)
    postgres_user: str = Field(min_length=1)
    postgres_password: SecretStr
    postgres_host: str = Field(default="localhost", min_length=1)
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("postgres_db", "postgres_user", "postgres_host")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value must not be empty or whitespace.")
        return stripped

    @field_validator("postgres_password")
    @classmethod
    def _validate_password_non_blank(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("POSTGRES_PASSWORD must not be empty or whitespace.")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @property
    def database_url(self) -> URL:
        """Build a SQLAlchemy URL for the synchronous Psycopg 3 driver."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def safe_database_url(self) -> str:
        """Return a password-redacted database URL safe for logging and diagnostics."""
        return self.database_url.render_as_string(hide_password=True)


def get_settings() -> Settings:
    """Load and validate infrastructure settings on demand."""
    return Settings()  # type: ignore[call-arg]


class DatasetConfig(BaseModel):
    """Identity settings for a dataset."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def _validate_dataset_id(cls, value: str) -> str:
        if not _IDENTIFIER_PATTERN.match(value):
            raise ValueError(
                "Dataset id must match '^[a-z0-9][a-z0-9_-]{0,63}$' "
                "(lowercase letters, digits, hyphens, or underscores)."
            )
        return value

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Dataset name must not be blank.")
        return stripped


class SourceConfig(BaseModel):
    """Data source settings describing where original documents reside."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["local"]
    path: Path
    recursive: bool = True

    @field_validator("path", mode="before")
    @classmethod
    def _validate_non_empty_path(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Source path must not be empty.")
        return value


class IngestionConfig(BaseModel):
    """Ingestion rules such as allowed file extensions and hashing behavior."""

    model_config = ConfigDict(extra="forbid")

    allowed_extensions: list[str] = Field(min_length=1)
    hash_algorithm: Literal["sha256"] = "sha256"
    detect_changes: bool = True
    detect_deletions: bool = True

    @field_validator("allowed_extensions")
    @classmethod
    def _normalize_extensions(cls, extensions: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for raw_ext in extensions:
            cleaned = raw_ext.strip().lower()
            if not cleaned:
                raise ValueError("File extensions must not be empty.")
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            if not _EXTENSION_PATTERN.match(cleaned):
                raise ValueError(
                    f"Invalid file extension '{raw_ext}'. "
                    "Extensions must contain alphanumeric characters (e.g. '.pdf', '.txt')."
                )
            if cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
        return normalized


class StorageConfig(BaseModel):
    """Managed raw document storage settings."""

    model_config = ConfigDict(extra="forbid")

    raw_path: Path

    @field_validator("raw_path", mode="before")
    @classmethod
    def _validate_non_empty_path(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Storage raw_path must not be empty.")
        return value


class DatasetPipelineConfig(BaseModel):
    """Complete validated YAML configuration for a dataset ingestion pipeline."""

    model_config = ConfigDict(extra="forbid")

    dataset: DatasetConfig
    source: SourceConfig
    ingestion: IngestionConfig
    storage: StorageConfig

    @model_validator(mode="after")
    def _resolve_and_validate_paths(self, info: ValidationInfo) -> DatasetPipelineConfig:
        context = info.context if isinstance(info.context, dict) else {}
        project_root = context.get("project_root")
        root = Path(project_root).resolve() if project_root is not None else get_project_root()

        resolved_source = _resolve_path(self.source.path, root)
        resolved_raw = _resolve_path(self.storage.raw_path, root)

        if _paths_overlap(resolved_source, resolved_raw):
            raise ValueError(
                "Source path and raw storage path must not be identical or nested "
                f"(source='{resolved_source}', raw='{resolved_raw}')."
            )

        self.source.path = resolved_source
        self.storage.raw_path = resolved_raw
        return self


def _resolve_path(path: Path, project_root: Path) -> Path:
    """Resolve relative paths against ``project_root`` and normalize absolute paths."""
    if path.is_absolute():
        return path.resolve()
    return (project_root / path).resolve()


def _paths_overlap(first: Path, second: Path) -> bool:
    """Return True if two directories are equal or one is nested inside the other."""
    return first == second or first.is_relative_to(second) or second.is_relative_to(first)


def validate_dataset_paths(configs: list[DatasetPipelineConfig]) -> None:
    """Reject source and raw directory overlaps across datasets."""
    for index, first in enumerate(configs):
        for second in configs[index + 1 :]:
            for left in (first.source.path, first.storage.raw_path):
                for right in (second.source.path, second.storage.raw_path):
                    if _paths_overlap(left.resolve(), right.resolve()):
                        raise ValueError(f"Dataset paths overlap: '{left}' and '{right}'.")


def load_dataset_config(
    path: Path,
    *,
    project_root: Path | None = None,
) -> DatasetPipelineConfig:
    """Load and validate a dataset YAML configuration file.

    Args:
        path: Path to a YAML dataset configuration file.
        project_root: Optional root directory used to resolve relative paths.
            Defaults to the repository root containing ``pyproject.toml``.

    Returns:
        A validated ``DatasetPipelineConfig`` instance with resolved paths.

    Raises:
        FileNotFoundError: If the YAML file does not exist.
        ValueError: If the file cannot be parsed as a YAML mapping.
        pydantic.ValidationError: If the configuration violates schema rules.
    """
    root = project_root.resolve() if project_root is not None else get_project_root()
    config_path = path if path.is_absolute() or path.exists() else root / path

    if not config_path.is_file():
        raise FileNotFoundError(f"Dataset configuration file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as file_obj:
        try:
            raw_data = yaml.safe_load(file_obj)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML syntax in '{config_path}': {exc}") from exc

    if not isinstance(raw_data, dict):
        raise ValueError(
            f"Dataset configuration in '{config_path}' must be a YAML mapping at the top level."
        )

    return DatasetPipelineConfig.model_validate(raw_data, context={"project_root": root})
