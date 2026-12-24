"""Document quality decisions and auditable revalidation of normalized evidence."""

import re
import uuid
from collections.abc import Sequence

from rag.core.config import NormalizationConfig
from rag.parsing.schemas import (
    BlockType,
    DocumentQualityAssessment,
    NormalizedBlock,
    ParsedDocument,
    ParseStatus,
    QualityDecision,
    QualityFinding,
    QualitySeverity,
    VisualLimitation,
)

_CORRUPT = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def assess_document_quality(
    parsed_document: ParsedDocument,
    normalized_blocks: Sequence[NormalizedBlock],
    *,
    config: NormalizationConfig | None = None,
    parent_assessment_id: uuid.UUID | None = None,
    review_reason: str | None = None,
) -> DocumentQualityAssessment:
    """Evaluate document-wide thresholds and retain locations of affected blocks."""
    config = config or NormalizationConfig()
    findings: list[QualityFinding] = []

    def report(
        name: str,
        severity: QualitySeverity,
        message: str,
        location: NormalizedBlock | VisualLimitation | None = None,
    ) -> None:
        findings.append(
            QualityFinding(
                check_name=name,
                severity=severity,
                message=message,
                block_index=location.block_index if location else None,
                page_number=location.page_number if location else None,
                source_ref=getattr(location, "source_ref", None),
            )
        )

    if parsed_document.status == ParseStatus.FAILED:
        report("parse_failed", QualitySeverity.ERROR, "Document parsing failed.")

    char_count = 0
    raw_total = normalized_total = raw_corrupt = normalized_corrupt = 0
    corrupted = []
    seen: set[str] = set()
    duplicates = []
    for block in normalized_blocks:
        text = block.normalized_text
        evidence = text
        if block.block_type == BlockType.TABLE:
            evidence = "".join(
                row.replace("|", "")
                for row in text.splitlines()
                if not re.fullmatch(r"[|:\s-]+", row)
            )
        char_count += sum(not char.isspace() for char in evidence)
        raw_total += len(block.raw_text)
        normalized_total += len(text)
        bad_raw = len(_CORRUPT.findall(block.raw_text))
        bad_normalized = len(_CORRUPT.findall(text))
        if bad_raw or bad_normalized:
            raw_corrupt += bad_raw
            normalized_corrupt += bad_normalized
            corrupted.append(block)

        if block.block_type != BlockType.IMAGE and text.strip():
            if text in seen:
                duplicates.append(block)
            seen.add(text)

        if not (getattr(block, "source_ref", None) or "").strip():
            report(
                "missing_source_location",
                QualitySeverity.WARNING,
                "Missing source reference.",
                block,
            )
        if parsed_document.detected_format == "pdf" and block.page_number is None:
            report(
                "missing_source_location",
                QualitySeverity.WARNING,
                "Missing PDF page number.",
                block,
            )

    if char_count < config.min_non_whitespace_chars:
        report(
            "empty_normalized_text",
            QualitySeverity.WARNING if char_count else QualitySeverity.ERROR,
            f"Found {char_count} non-whitespace characters, "
            f"below the minimum of {config.min_non_whitespace_chars}.",
        )

    # Check both representations separately so cleanup cannot dilute raw corruption.
    ratio = max(raw_corrupt / (raw_total or 1), normalized_corrupt / (normalized_total or 1))
    for block in corrupted:
        report(
            "corrupt_characters",
            QualitySeverity.ERROR
            if ratio > config.max_corrupt_char_ratio
            else QualitySeverity.WARNING,
            f"Found {raw_corrupt} corrupt characters in {raw_total} raw characters "
            f"and {normalized_corrupt} in {normalized_total} normalized characters.",
            block,
        )

    count = len(seen) + len(duplicates)
    if count >= 4 and len(duplicates) / count > config.max_duplicate_block_ratio:
        for block in duplicates:
            report(
                "excessive_repetition",
                QualitySeverity.WARNING,
                f"{len(duplicates)} of {count} text blocks repeat an earlier block.",
                block,
            )

    for limitation in parsed_document.visual_limitations:
        report(
            "visual_limitation",
            QualitySeverity.WARNING
            if config.review_on_unextracted_visuals
            else QualitySeverity.INFO,
            limitation.reason,
            limitation,
        )

    severities = {finding.severity for finding in findings}
    if QualitySeverity.ERROR in severities:
        decision = QualityDecision.FAILED
    elif QualitySeverity.WARNING in severities:
        decision = QualityDecision.REVIEW
    else:
        decision = QualityDecision.PASS
    return DocumentQualityAssessment(
        decision=decision,
        normalization_version=config.rule_version,
        quality_config_hash=config.config_hash(),
        findings=findings,
        parent_assessment_id=parent_assessment_id,
        review_reason=review_reason,
    )


def revalidate_assessment(
    previous_assessment_id: uuid.UUID,
    previous_decision: QualityDecision,
    parsed_document: ParsedDocument,
    normalized_blocks: Sequence[NormalizedBlock],
    *,
    reason: str,
    config: NormalizationConfig | None = None,
    approve_review: bool = False,
) -> DocumentQualityAssessment:
    """Rerun all checks, allowing a reviewer to accept warnings only."""
    reason = reason.strip()
    if not reason:
        raise ValueError("A non-blank review reason is required.")
    assessment = assess_document_quality(
        parsed_document,
        normalized_blocks,
        config=config,
        parent_assessment_id=previous_assessment_id,
        review_reason=reason,
    )
    if approve_review:
        if QualityDecision.FAILED in (previous_decision, assessment.decision):
            raise ValueError("Cannot approve a FAILED document.")
        if assessment.decision == QualityDecision.REVIEW:
            assessment.findings.append(
                QualityFinding(
                    check_name="manual_review_approved",
                    severity=QualitySeverity.INFO,
                    message=reason,
                )
            )
            assessment.decision = QualityDecision.PASS
    return assessment
