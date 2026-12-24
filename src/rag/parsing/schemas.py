"""Pydantic v2 data contracts and enums for document parsing, normalization, and quality."""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rag.core.config import ImageProcessingMode as ImageProcessingMode

OCR_FAILURE_REASON = "ocr_conversion_failed"
VLM_FAILURE_REASON = "vlm_request_failed"


def _require_non_blank(value: str, *, strip: bool = True) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Value must not be empty or whitespace.")
    return stripped if strip else value


class ParseStatus(StrEnum):
    """Outcome of parsing a single document version."""

    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class BlockType(StrEnum):
    """Normalized structural role of an extracted document block."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    IMAGE = "image"
    CODE = "code"
    OTHER = "other"


class VisualStatus(StrEnum):
    """Extraction outcome for visual content associated with a parsed block."""

    NOT_APPLICABLE = "not_applicable"
    OCR_EXTRACTED = "ocr_extracted"
    OCR_EMPTY = "ocr_empty"
    OCR_FAILED = "ocr_failed"
    VLM_EXTRACTED = "vlm_extracted"
    VLM_EMPTY = "vlm_empty"
    VLM_FAILED = "vlm_failed"
    UNEXTRACTED_OCR_DISABLED = "unextracted_ocr_disabled"
    MISSING_BITMAP = "missing_bitmap"
    SKIPPED_SIZE_LIMIT = "skipped_size_limit"


class QualityDecision(StrEnum):
    """Document-level quality gate outcome after normalization."""

    PASS = "PASS"
    REVIEW = "REVIEW"
    FAILED = "FAILED"


class QualitySeverity(StrEnum):
    """Severity level of an individual quality finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class SpanMapping(BaseModel):
    """Half-open character offset mapping between normalized and raw block text."""

    model_config = ConfigDict(extra="forbid")

    norm_start: int = Field(ge=0)
    norm_end: int = Field(ge=0)
    raw_start: int = Field(ge=0)
    raw_end: int = Field(ge=0)

    @model_validator(mode="after")
    def _validate_intervals(self) -> SpanMapping:
        if self.norm_end < self.norm_start:
            raise ValueError("norm_end must be greater than or equal to norm_start.")
        if self.raw_end < self.raw_start:
            raise ValueError("raw_end must be greater than or equal to raw_start.")
        return self


class VisualLimitation(BaseModel):
    """Recorded visual content gap when an image or graphic cannot be fully extracted."""

    model_config = ConfigDict(extra="forbid")

    block_index: int = Field(ge=0)
    source_ref: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    reason: str = Field(min_length=1)
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)

    @field_validator("source_ref", "reason")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)


class ParsedBlock(BaseModel):
    """Single structural block extracted from a source document prior to normalization."""

    model_config = ConfigDict(extra="forbid")

    block_index: int = Field(ge=0)
    block_type: BlockType
    raw_text: str
    page_number: int | None = Field(default=None, ge=1)
    source_ref: str = Field(min_length=1)
    visual_status: VisualStatus = VisualStatus.NOT_APPLICABLE
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_ref")
    @classmethod
    def _validate_source_ref(cls, value: str) -> str:
        return _require_non_blank(value)


class ParsedDocument(BaseModel):
    """Structured parse output and provenance for a document version."""

    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID | None = None
    parser_name: str = Field(min_length=1)
    parser_version: str = Field(min_length=1)
    parser_config_hash: str = Field(min_length=1)
    detected_format: str | None = None
    status: ParseStatus
    duration_ms: int = Field(ge=0)
    blocks: list[ParsedBlock] = Field(default_factory=list)
    visual_limitations: list[VisualLimitation] = Field(default_factory=list)
    error_message: str | None = None

    @field_validator("parser_name", "parser_version", "parser_config_hash")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)

    @model_validator(mode="after")
    def _validate_document_invariants(self) -> ParsedDocument:
        if self.status == ParseStatus.FAILED and (
            self.error_message is None or not self.error_message.strip()
        ):
            raise ValueError("error_message must be non-blank when status is FAILED.")

        for expected_index, block in enumerate(self.blocks):
            if block.block_index != expected_index:
                raise ValueError(
                    "blocks must have contiguous block_index starting at 0 "
                    f"(expected {expected_index}, got {block.block_index})."
                )
        return self


class NormalizedBlock(BaseModel):
    """Cleaned block text paired with character-level provenance back to raw text."""

    model_config = ConfigDict(extra="forbid")

    block_index: int = Field(ge=0)
    block_type: BlockType
    page_number: int | None = Field(default=None, ge=1)
    source_ref: str = Field(min_length=1)
    normalization_version: str = Field(min_length=1)
    raw_text: str
    normalized_text: str
    span_map: list[SpanMapping] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_ref", "normalization_version")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)

    @model_validator(mode="after")
    def _validate_span_map(self) -> NormalizedBlock:
        norm_len = len(self.normalized_text)
        raw_len = len(self.raw_text)
        cursor = 0

        for span in self.span_map:
            if span.norm_end > norm_len:
                raise ValueError(
                    f"SpanMapping norm_end ({span.norm_end}) exceeds "
                    f"len(normalized_text) ({norm_len})."
                )
            if span.raw_end > raw_len:
                raise ValueError(
                    f"SpanMapping raw_end ({span.raw_end}) exceeds len(raw_text) ({raw_len})."
                )
            if span.norm_start != cursor:
                raise ValueError("span_map entries must be ordered and contiguous from zero.")
            if span.norm_end <= span.norm_start or span.raw_end <= span.raw_start:
                raise ValueError("span_map entries must cover non-empty intervals.")
            cursor = span.norm_end
        if cursor != norm_len:
            raise ValueError("span_map must cover the entire normalized text.")
        return self


class QualityFinding(BaseModel):
    """Single rule evaluation finding emitted during document quality assessment."""

    model_config = ConfigDict(extra="forbid")

    check_name: str = Field(min_length=1)
    severity: QualitySeverity
    message: str = Field(min_length=1)
    block_index: int | None = Field(default=None, ge=0)
    page_number: int | None = Field(default=None, ge=1)
    source_ref: str | None = None

    @field_validator("check_name", "message")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)


class DocumentQualityAssessment(BaseModel):
    """Aggregate quality gate decision and findings for a normalized document version."""

    model_config = ConfigDict(extra="forbid")

    decision: QualityDecision
    normalization_version: str = Field(min_length=1)
    quality_config_hash: str | None = None
    findings: list[QualityFinding] = Field(default_factory=list)
    review_reason: str | None = None
    parent_assessment_id: uuid.UUID | None = None

    @field_validator("normalization_version", "quality_config_hash")
    @classmethod
    def _validate_non_blank(cls, value: str | None) -> str | None:
        return _require_non_blank(value) if value is not None else None


class PreparationItemResult(BaseModel):
    """Per-document outcome produced by a parsing and normalization preparation run."""

    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID
    document_id: uuid.UUID
    source_id: str = Field(min_length=1)
    parse_status: ParseStatus
    quality_decision: QualityDecision
    skipped: bool = False
    block_count: int = Field(default=0, ge=0)
    visual_limitations_count: int = Field(default=0, ge=0)
    error_message: str | None = None

    @field_validator("source_id")
    @classmethod
    def _validate_source_id(cls, value: str) -> str:
        return _require_non_blank(value, strip=False)


class PreparationReport(BaseModel):
    """Dataset-level summary report for a parsing and normalization run."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1)
    parser_name: str = Field(min_length=1)
    parser_version: str = Field(min_length=1)
    parser_config_hash: str = Field(min_length=1)
    normalization_version: str = Field(min_length=1)
    processed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    review: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    visual_limitations_total: int = Field(default=0, ge=0)
    items: list[PreparationItemResult] = Field(default_factory=list)

    @field_validator(
        "dataset_id",
        "parser_name",
        "parser_version",
        "parser_config_hash",
        "normalization_version",
    )
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        return _require_non_blank(value)
