"""Quality decisions and revalidation using synthetic parser output."""

import uuid

import pytest

from rag.core.config import NormalizationConfig
from rag.parsing.normalization import normalize_blocks
from rag.parsing.quality import assess_document_quality, revalidate_assessment
from rag.parsing.schemas import (
    BlockType,
    ParsedBlock,
    ParsedDocument,
    ParseStatus,
    QualityDecision,
    QualitySeverity,
    VisualLimitation,
)

_LONG = "A complete synthetic paragraph."


def _document(*texts: str) -> ParsedDocument:
    return ParsedDocument(
        parser_name="synthetic",
        parser_version="1",
        parser_config_hash="abc",
        detected_format="txt",
        status=ParseStatus.SUCCESS,
        duration_ms=0,
        blocks=[
            ParsedBlock(
                block_index=i,
                block_type=BlockType.PARAGRAPH,
                source_ref=f"#/texts/{i}",
                raw_text=text,
            )
            for i, text in enumerate(texts)
        ],
    )


@pytest.mark.parametrize(
    ("texts", "decision"),
    [
        ([], QualityDecision.FAILED),
        ([" \n\t "], QualityDecision.FAILED),
        (["a b", " \nc "], QualityDecision.REVIEW),
        (["a b", "c\nd"], QualityDecision.PASS),
    ],
)
def test_document_non_whitespace_threshold(texts: list[str], decision: QualityDecision) -> None:
    doc = _document(*texts)
    config = NormalizationConfig(min_non_whitespace_chars=4, rule_version="test-v1")
    result = assess_document_quality(
        doc, normalize_blocks(doc.blocks, config=config), config=config
    )
    assert result.decision == decision
    assert result.normalization_version == "test-v1"
    assert result.quality_config_hash == config.config_hash()
    if decision == QualityDecision.PASS:
        assert not result.findings
    else:
        (finding,) = result.findings
        assert finding.check_name == "empty_normalized_text"
        assert finding.severity == (
            QualitySeverity.ERROR if decision == QualityDecision.FAILED else QualitySeverity.WARNING
        )


@pytest.mark.parametrize(
    ("cell", "decision"),
    [
        ("", QualityDecision.FAILED),
        ("AB-12", QualityDecision.REVIEW),
        (_LONG, QualityDecision.PASS),
    ],
)
def test_table_counts_only_cell_evidence(cell: str, decision: QualityDecision) -> None:
    doc = _document(f"| | | | | |\n|:---|---:|---|---|---|\n| {cell} | | | | |")
    doc.blocks[0].block_type = BlockType.TABLE
    result = assess_document_quality(doc, normalize_blocks(doc.blocks))
    assert result.decision == decision
    if not cell:
        (finding,) = result.findings
        assert finding.check_name == "empty_normalized_text"
        assert finding.severity == QualitySeverity.ERROR


def test_failed_parse_takes_precedence_over_warnings() -> None:
    doc = _document("short").model_copy(
        update={"status": ParseStatus.FAILED, "error_message": "synthetic failure"}
    )
    blocks = normalize_blocks(doc.blocks)
    result = assess_document_quality(doc, blocks)
    assert result.decision == QualityDecision.FAILED
    assert {(f.check_name, f.severity) for f in result.findings} == {
        ("parse_failed", QualitySeverity.ERROR),
        ("empty_normalized_text", QualitySeverity.WARNING),
    }
    with pytest.raises(ValueError, match="FAILED"):
        revalidate_assessment(
            uuid.uuid4(), QualityDecision.REVIEW, doc, blocks, reason="checked", approve_review=True
        )


@pytest.mark.parametrize("bad", ["\ufffd", "\x00", "\x1a", "\x7f", "\x81"])
@pytest.mark.parametrize(
    ("clean_chars", "decision", "severity"),
    [
        (48, QualityDecision.FAILED, QualitySeverity.ERROR),
        (49, QualityDecision.REVIEW, QualitySeverity.WARNING),
        (50, QualityDecision.REVIEW, QualitySeverity.WARNING),
    ],
)
def test_corruption_ratio_and_location(
    bad: str, clean_chars: int, decision: QualityDecision, severity: QualitySeverity
) -> None:
    doc = _document("a" * clean_chars, bad)
    doc.blocks[1].page_number = 4
    result = assess_document_quality(doc, normalize_blocks(doc.blocks))
    assert result.decision == decision
    (finding,) = result.findings
    assert finding.check_name == "corrupt_characters"
    assert finding.severity == severity
    assert (finding.block_index, finding.source_ref, finding.page_number) == (1, "#/texts/1", 4)


def test_corruption_after_whitespace_collapse_exceeds_limit() -> None:
    doc = _document("a" * 20 + " " * 100 + "\ufffd")
    result = assess_document_quality(doc, normalize_blocks(doc.blocks))
    assert result.decision == QualityDecision.FAILED
    assert [f.check_name for f in result.findings] == ["corrupt_characters"]


def test_repetition_excludes_images_and_empty_blocks_and_requires_four_text_blocks() -> None:
    doc = _document(_LONG, _LONG, _LONG, "", _LONG)
    doc.blocks[-1].block_type = BlockType.IMAGE
    assert (
        assess_document_quality(doc, normalize_blocks(doc.blocks)).decision == QualityDecision.PASS
    )
    doc.blocks[-1].block_type = BlockType.PARAGRAPH
    blocks = normalize_blocks(doc.blocks)
    result = assess_document_quality(doc, blocks)
    assert result.decision == QualityDecision.REVIEW
    assert {f.check_name for f in result.findings} == {"excessive_repetition"}
    assert {f.block_index for f in result.findings} == {1, 2, 4}
    config = NormalizationConfig(max_duplicate_block_ratio=0.75)
    assert assess_document_quality(doc, blocks, config=config).decision == QualityDecision.PASS


@pytest.mark.parametrize("missing", ["page_number", "source_ref"])
def test_missing_source_location(missing: str) -> None:
    doc = _document(_LONG)
    doc.detected_format = "pdf"
    blocks = normalize_blocks(doc.blocks)
    if missing == "source_ref":
        blocks[0] = blocks[0].model_copy(update={"page_number": 1, "source_ref": " "})
    result = assess_document_quality(doc, blocks)
    assert result.decision == QualityDecision.REVIEW
    (finding,) = result.findings
    assert finding.check_name == "missing_source_location"
    assert finding.severity == QualitySeverity.WARNING
    assert finding.block_index == 0
    assert finding.page_number == blocks[0].page_number
    assert finding.source_ref == blocks[0].source_ref


def test_missing_source_reference_on_unvalidated_block() -> None:
    doc = _document(_LONG)
    blocks = normalize_blocks(doc.blocks)
    del blocks[0].source_ref
    result = assess_document_quality(doc, blocks)
    assert result.decision == QualityDecision.REVIEW
    (finding,) = result.findings
    assert finding.check_name == "missing_source_location"
    assert finding.source_ref is None


@pytest.mark.parametrize("review", [True, False])
def test_each_visual_limitation_records_reason_and_location(review: bool) -> None:
    doc = _document(_LONG, "", "")
    for index, reason in enumerate(["missing_bitmap", "ocr_disabled"], 1):
        doc.blocks[index].block_type = BlockType.IMAGE
        doc.visual_limitations.append(
            VisualLimitation(
                block_index=index,
                source_ref=doc.blocks[index].source_ref,
                page_number=index,
                reason=reason,
            )
        )
    config = NormalizationConfig(review_on_unextracted_visuals=review)
    result = assess_document_quality(doc, normalize_blocks(doc.blocks), config=config)
    assert result.decision == (QualityDecision.REVIEW if review else QualityDecision.PASS)
    for finding, gap in zip(result.findings, doc.visual_limitations, strict=True):
        assert finding.check_name == "visual_limitation"
        assert finding.severity == (QualitySeverity.WARNING if review else QualitySeverity.INFO)
        assert finding.block_index == gap.block_index
        assert finding.source_ref == gap.source_ref
        assert finding.page_number == gap.page_number
        assert gap.reason in finding.message


@pytest.mark.parametrize("approve", [True, False])
def test_review_can_pass_after_correction_or_explicit_approval(approve: bool) -> None:
    doc = _document("short")
    parent = uuid.uuid4()
    previous = assess_document_quality(doc, normalize_blocks(doc.blocks))
    if not approve:
        doc.blocks[0].raw_text = _LONG
    result = revalidate_assessment(
        parent,
        previous.decision,
        doc,
        normalize_blocks(doc.blocks),
        reason="  verified source  ",
        approve_review=approve,
    )
    assert previous.decision == QualityDecision.REVIEW
    assert result.decision == QualityDecision.PASS
    assert result.parent_assessment_id == parent
    assert (
        result.quality_config_hash
        == previous.quality_config_hash
        == NormalizationConfig().config_hash()
    )
    assert result.review_reason == "verified source"
    if approve:
        warning, audit = result.findings
        assert warning.severity == QualitySeverity.WARNING
        assert audit.check_name == "manual_review_approved"
        assert audit.severity == QualitySeverity.INFO
        assert result.review_reason in audit.message
    else:
        assert not result.findings


def test_review_requires_a_reason_and_unresolved_warnings_stay_in_review() -> None:
    doc = _document("short")
    args = (uuid.uuid4(), QualityDecision.REVIEW, doc, normalize_blocks(doc.blocks))
    with pytest.raises(ValueError, match="reason"):
        revalidate_assessment(*args, reason=" \t")
    result = revalidate_assessment(*args, reason="rechecked")
    assert result.decision == QualityDecision.REVIEW


@pytest.mark.parametrize(
    ("previous", "text"), [(QualityDecision.REVIEW, ""), (QualityDecision.FAILED, "short")]
)
def test_approval_cannot_override_failure(previous: QualityDecision, text: str) -> None:
    doc = _document(text)
    with pytest.raises(ValueError, match="FAILED"):
        revalidate_assessment(
            uuid.uuid4(),
            previous,
            doc,
            normalize_blocks(doc.blocks),
            reason="checked",
            approve_review=True,
        )
