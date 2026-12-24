"""Unit tests for Pydantic v2 parsing, normalization, and quality data contracts."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from rag.parsing import (
    BlockType,
    DocumentQualityAssessment,
    ImageProcessingMode,
    NormalizedBlock,
    ParsedBlock,
    ParsedDocument,
    ParseStatus,
    PreparationItemResult,
    PreparationReport,
    QualityDecision,
    QualityFinding,
    QualitySeverity,
    SpanMapping,
    VisualLimitation,
    VisualStatus,
)


def _make_parsed_block(block_index: int = 0, **overrides: object) -> ParsedBlock:
    data: dict[str, object] = {
        "block_index": block_index,
        "block_type": BlockType.PARAGRAPH,
        "raw_text": f"Block {block_index} text",
        "page_number": 1,
        "source_ref": f"#/texts/{block_index}",
    }
    data.update(overrides)
    return ParsedBlock.model_validate(data)


def test_enum_values_match_contract() -> None:
    assert [m.value for m in ImageProcessingMode] == ["none", "ocr", "vlm"]
    assert [m.value for m in ParseStatus] == ["SUCCESS", "FAILED"]
    assert [m.value for m in BlockType] == [
        "heading",
        "paragraph",
        "list_item",
        "table",
        "image",
        "code",
        "other",
    ]
    assert [m.value for m in VisualStatus] == [
        "not_applicable",
        "ocr_extracted",
        "ocr_empty",
        "ocr_failed",
        "vlm_extracted",
        "vlm_empty",
        "vlm_failed",
        "unextracted_ocr_disabled",
        "missing_bitmap",
        "skipped_size_limit",
    ]
    assert [m.value for m in QualityDecision] == ["PASS", "REVIEW", "FAILED"]
    assert [m.value for m in QualitySeverity] == ["info", "warning", "error"]


def test_span_mapping_validates_half_open_bounds() -> None:
    valid = SpanMapping(norm_start=0, norm_end=5, raw_start=2, raw_end=8)
    assert valid.norm_start == 0
    assert valid.raw_end == 8

    empty_interval = SpanMapping(norm_start=3, norm_end=3, raw_start=4, raw_end=4)
    assert empty_interval.norm_start == empty_interval.norm_end == 3

    with pytest.raises(ValidationError):
        SpanMapping(norm_start=-1, norm_end=0, raw_start=0, raw_end=0)

    with pytest.raises(ValidationError):
        SpanMapping(norm_start=5, norm_end=4, raw_start=0, raw_end=5)

    with pytest.raises(ValidationError):
        SpanMapping(norm_start=0, norm_end=5, raw_start=6, raw_end=5)

    with pytest.raises(ValidationError):
        SpanMapping(
            norm_start=0,
            norm_end=1,
            raw_start=0,
            raw_end=1,
            extra_field=123,  # type: ignore[call-arg]
        )


def test_visual_limitation_validation() -> None:
    limitation = VisualLimitation(
        block_index=2,
        source_ref="#/pictures/0",
        page_number=3,
        reason="ocr_disabled",
        width=640,
        height=480,
    )
    assert limitation.page_number == 3
    assert limitation.width == 640

    minimal = VisualLimitation(block_index=0, source_ref="#/pictures/1", reason="missing_bitmap")
    assert minimal.page_number is None
    assert minimal.width is None
    assert minimal.height is None

    for bad_kwargs in (
        {"block_index": -1, "source_ref": "#/p/0", "reason": "r"},
        {"block_index": 0, "source_ref": "   ", "reason": "r"},
        {"block_index": 0, "source_ref": "#/p/0", "reason": "  "},
        {"block_index": 0, "source_ref": "#/p/0", "reason": "r", "page_number": 0},
        {"block_index": 0, "source_ref": "#/p/0", "reason": "r", "width": 0},
        {"block_index": 0, "source_ref": "#/p/0", "reason": "r", "height": 0},
    ):
        with pytest.raises(ValidationError):
            VisualLimitation.model_validate(bad_kwargs)


def test_parsed_block_defaults_and_constraints() -> None:
    first = ParsedBlock(
        block_index=0,
        block_type=BlockType.IMAGE,
        raw_text="",
        source_ref="#/pictures/0",
    )
    second = ParsedBlock(
        block_index=1,
        block_type=BlockType.PARAGRAPH,
        raw_text="Hello",
        source_ref="#/texts/0",
    )

    assert first.visual_status == VisualStatus.NOT_APPLICABLE
    assert first.page_number is None
    first.metadata["caption"] = "Figure 1"
    assert second.metadata == {}

    with pytest.raises(ValidationError):
        ParsedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            raw_text="x",
            source_ref="  ",
        )

    with pytest.raises(ValidationError):
        ParsedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            raw_text="x",
            page_number=0,
            source_ref="#/texts/0",
        )


def test_parsed_document_accepts_contiguous_blocks_and_empty_blocks() -> None:
    doc = ParsedDocument(
        version_id=uuid.uuid4(),
        parser_name="docling",
        parser_version="2.159.1",
        parser_config_hash="a" * 64,
        detected_format="pdf",
        status=ParseStatus.SUCCESS,
        duration_ms=42,
        blocks=[_make_parsed_block(0), _make_parsed_block(1)],
    )
    assert len(doc.blocks) == 2
    assert doc.visual_limitations == []

    empty_doc = ParsedDocument(
        parser_name="docling",
        parser_version="2.159.1",
        parser_config_hash="a" * 64,
        status=ParseStatus.SUCCESS,
        duration_ms=0,
    )
    assert empty_doc.blocks == []


@pytest.mark.parametrize(
    "bad_indices",
    [
        [1],
        [0, 2],
        [1, 0],
        [0, 0],
        [0, 1, 3],
    ],
)
def test_parsed_document_rejects_non_contiguous_block_indices(bad_indices: list[int]) -> None:
    with pytest.raises(ValidationError, match="contiguous block_index"):
        ParsedDocument(
            parser_name="docling",
            parser_version="2.159.1",
            parser_config_hash="a" * 64,
            status=ParseStatus.SUCCESS,
            duration_ms=10,
            blocks=[_make_parsed_block(idx) for idx in bad_indices],
        )


@pytest.mark.parametrize("error_message", [None, "", "   "])
def test_parsed_document_failed_requires_non_blank_error_message(
    error_message: str | None,
) -> None:
    with pytest.raises(ValidationError, match="error_message must be non-blank"):
        ParsedDocument(
            parser_name="docling",
            parser_version="2.159.1",
            parser_config_hash="a" * 64,
            status=ParseStatus.FAILED,
            duration_ms=15,
            error_message=error_message,
        )


def test_parsed_document_failed_with_error_message_is_valid() -> None:
    doc = ParsedDocument(
        parser_name="docling",
        parser_version="2.159.1",
        parser_config_hash="a" * 64,
        status=ParseStatus.FAILED,
        duration_ms=15,
        error_message="Corrupt PDF xref table.",
    )
    assert doc.status == ParseStatus.FAILED
    assert doc.error_message == "Corrupt PDF xref table."


@pytest.mark.parametrize("blank_field", ["parser_name", "parser_version", "parser_config_hash"])
def test_parsed_document_rejects_blank_provenance_fields(blank_field: str) -> None:
    payload: dict[str, object] = {
        "parser_name": "docling",
        "parser_version": "2.159.1",
        "parser_config_hash": "a" * 64,
        "status": ParseStatus.SUCCESS,
        "duration_ms": 5,
    }
    payload[blank_field] = "   "
    with pytest.raises(ValidationError):
        ParsedDocument.model_validate(payload)


def test_normalized_block_validates_span_bounds_and_order() -> None:
    block = NormalizedBlock(
        block_index=0,
        block_type=BlockType.PARAGRAPH,
        page_number=1,
        source_ref="#/texts/0",
        normalization_version="norm-v1",
        raw_text="Hello   world!",
        normalized_text="Hello world!",
        span_map=[
            SpanMapping(norm_start=0, norm_end=5, raw_start=0, raw_end=5),
            SpanMapping(norm_start=5, norm_end=6, raw_start=5, raw_end=8),
            SpanMapping(norm_start=6, norm_end=12, raw_start=8, raw_end=14),
        ],
    )
    assert len(block.span_map) == 3

    with pytest.raises(ValidationError, match="norm_end"):
        NormalizedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            source_ref="#/texts/0",
            normalization_version="norm-v1",
            raw_text="Hello",
            normalized_text="Hi",
            span_map=[SpanMapping(norm_start=0, norm_end=3, raw_start=0, raw_end=5)],
        )

    with pytest.raises(ValidationError, match="raw_end"):
        NormalizedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            source_ref="#/texts/0",
            normalization_version="norm-v1",
            raw_text="Hi",
            normalized_text="Hello",
            span_map=[SpanMapping(norm_start=0, norm_end=5, raw_start=0, raw_end=3)],
        )

    with pytest.raises(ValidationError, match="ordered"):
        NormalizedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            source_ref="#/texts/0",
            normalization_version="norm-v1",
            raw_text="Hello world",
            normalized_text="Hello world",
            span_map=[
                SpanMapping(norm_start=6, norm_end=11, raw_start=6, raw_end=11),
                SpanMapping(norm_start=0, norm_end=5, raw_start=0, raw_end=5),
            ],
        )

    with pytest.raises(ValidationError, match="ordered"):
        NormalizedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            source_ref="#/texts/0",
            normalization_version="norm-v1",
            raw_text="Hello world",
            normalized_text="Hello world",
            span_map=[
                SpanMapping(norm_start=0, norm_end=5, raw_start=0, raw_end=5),
                SpanMapping(norm_start=0, norm_end=3, raw_start=0, raw_end=3),
            ],
        )


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("abc", []),
        ("abc", [(1, 3, 0, 3)]),
        ("abc", [(0, 2, 0, 3)]),
        ("abc", [(0, 1, 0, 1), (2, 3, 2, 3)]),
        ("abc", [(0, 2, 0, 2), (1, 3, 1, 3)]),
        ("abc", [(0, 0, 0, 1), (0, 3, 0, 3)]),
        ("abc", [(0, 3, 0, 0)]),
        ("", [(0, 0, 0, 0)]),
    ],
)
def test_reject_incomplete_or_empty_spans(
    text: str, spans: list[tuple[int, int, int, int]]
) -> None:
    with pytest.raises(ValidationError):
        NormalizedBlock(
            block_index=0,
            block_type=BlockType.PARAGRAPH,
            source_ref="#/texts/0",
            normalization_version="norm-v1",
            raw_text="abc",
            normalized_text=text,
            span_map=[
                SpanMapping(norm_start=a, norm_end=b, raw_start=c, raw_end=d)
                for a, b, c, d in spans
            ],
        )


def test_quality_finding_and_assessment_contracts() -> None:
    finding = QualityFinding(
        check_name="corrupt_char_ratio",
        severity=QualitySeverity.WARNING,
        message="Replacement characters detected in extracted text.",
        block_index=0,
        page_number=1,
        source_ref="#/texts/0",
    )
    parent_id = uuid.uuid4()
    assessment = DocumentQualityAssessment(
        decision=QualityDecision.REVIEW,
        normalization_version="norm-v1",
        findings=[finding],
        review_reason="Manual check requested after warning.",
        parent_assessment_id=parent_id,
    )
    assert assessment.parent_assessment_id == parent_id
    assert assessment.quality_config_hash is None
    with pytest.raises(ValidationError):
        DocumentQualityAssessment(
            decision=QualityDecision.PASS, normalization_version="v1", quality_config_hash=" "
        )
    assert len(assessment.findings) == 1

    with pytest.raises(ValidationError):
        QualityFinding(check_name=" ", severity=QualitySeverity.INFO, message="ok")

    with pytest.raises(ValidationError):
        QualityFinding(check_name="check", severity=QualitySeverity.INFO, message=" ")

    with pytest.raises(ValidationError):
        DocumentQualityAssessment(decision=QualityDecision.PASS, normalization_version="  ")


def test_preparation_item_and_report_contracts() -> None:
    item = PreparationItemResult(
        version_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_id="docs/guide.pdf",
        parse_status=ParseStatus.SUCCESS,
        quality_decision=QualityDecision.PASS,
        block_count=4,
    )
    assert item.skipped is False
    assert item.visual_limitations_count == 0
    assert item.error_message is None

    report = PreparationReport(
        dataset_id="generic",
        parser_name="docling",
        parser_version="2.159.1",
        parser_config_hash="b" * 64,
        normalization_version="norm-v1",
        processed=1,
        passed=1,
        items=[item],
    )
    round_tripped = PreparationReport.model_validate(report.model_dump(mode="json"))
    assert round_tripped == report

    with pytest.raises(ValidationError):
        PreparationItemResult(
            version_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            source_id="   ",
            parse_status=ParseStatus.SUCCESS,
            quality_decision=QualityDecision.PASS,
        )


@pytest.mark.parametrize(
    "counter_field",
    [
        "processed",
        "skipped",
        "passed",
        "review",
        "failed",
        "visual_limitations_total",
    ],
)
def test_preparation_report_rejects_negative_counters(counter_field: str) -> None:
    payload: dict[str, object] = {
        "dataset_id": "generic",
        "parser_name": "docling",
        "parser_version": "2.159.1",
        "parser_config_hash": "b" * 64,
        "normalization_version": "norm-v1",
        counter_field: -1,
    }
    with pytest.raises(ValidationError):
        PreparationReport.model_validate(payload)


def test_models_forbid_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ParsedDocument(
            parser_name="docling",
            parser_version="2.159.1",
            parser_config_hash="a" * 64,
            status=ParseStatus.SUCCESS,
            duration_ms=1,
            unexpected=True,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        DocumentQualityAssessment(
            decision=QualityDecision.PASS,
            normalization_version="norm-v1",
            unexpected="no",  # type: ignore[call-arg]
        )
