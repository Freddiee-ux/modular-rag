"""Pydantic v2 data contracts and enums for dataset ingestion."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


class ChangeType(StrEnum):
    """Document lifecycle change classification produced during ingestion."""

    NEW = "NEW"
    MODIFIED = "MODIFIED"
    UNCHANGED = "UNCHANGED"
    DELETED = "DELETED"
    REACTIVATED = "REACTIVATED"


class IngestionRunStatus(StrEnum):
    """Overall execution status of an ingestion run."""

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    FAILED = "FAILED"


class IngestionItemStatus(StrEnum):
    """Processing outcome of an individual source document within a run."""

    SUCCESS = "SUCCESS"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


class SourceDocument(BaseModel):
    """Standardized representation of a discovered source document."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    file_name: str = Field(min_length=1)
    file_path: Path
    file_extension: str = Field(min_length=1)
    file_size: int = Field(ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("dataset_id", "source_id", "file_name")
    @classmethod
    def _validate_non_blank(cls, value: str, info: ValidationInfo) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field value must not be empty or whitespace.")
        return stripped if info.field_name == "dataset_id" else value

    @field_validator("file_extension")
    @classmethod
    def _normalize_extension(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned or cleaned == ".":
            raise ValueError("file_extension must not be empty.")
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        return cleaned


class IngestionResult(BaseModel):
    """Processing result of a single source document during ingestion."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1)
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    change_type: ChangeType | None = None
    status: IngestionItemStatus
    error_message: str | None = None

    @field_validator("source_id")
    @classmethod
    def _validate_source_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("source_id must not be empty or whitespace.")
        return value


class IngestionReport(BaseModel):
    """Summary counters and metadata for a single ingestion run."""

    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    dataset_id: str = Field(min_length=1)
    status: IngestionRunStatus
    discovered: int = Field(default=0, ge=0)
    new: int = Field(default=0, ge=0)
    modified: int = Field(default=0, ge=0)
    unchanged: int = Field(default=0, ge=0)
    deleted: int = Field(default=0, ge=0)
    reactivated: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    ready_for_parsing: int = Field(default=0, ge=0)
    started_at: datetime
    finished_at: datetime | None = None
