"""PostgreSQL repository for parsed documents, normalized blocks, and quality assessments."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, aliased, contains_eager

from rag.models import (
    Document,
    DocumentQualityAssessmentRecord,
    DocumentVersion,
    NormalizedBlockRecord,
    ParsedBlockRecord,
    ParsedDocumentRecord,
)
from rag.parsing.schemas import (
    DocumentQualityAssessment,
    NormalizedBlock,
    ParsedDocument,
    QualityDecision,
)


def _is_latest_version() -> ColumnElement[bool]:
    """Return a SQL predicate matching only the highest version_number per document."""
    newer = aliased(DocumentVersion)
    return ~(
        select(newer.version_id)
        .where(
            newer.document_id == DocumentVersion.document_id,
            newer.version_number > DocumentVersion.version_number,
        )
        .exists()
    )


class ParsingRepository:
    """Encapsulates SQLAlchemy persistence for parsing, normalization, and quality gates."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_active_latest_versions(
        self,
        dataset_id: str,
        *,
        version_id: uuid.UUID | None = None,
    ) -> list[tuple[Document, DocumentVersion]]:
        """Return active documents in a dataset paired with their latest version.

        When ``version_id`` is provided, returns that single version only if it belongs
        to an active document in ``dataset_id``, raising ``ValueError`` otherwise.
        """
        if version_id is not None:
            row = self.session.execute(
                select(Document, DocumentVersion)
                .join(DocumentVersion, DocumentVersion.document_id == Document.document_id)
                .where(
                    DocumentVersion.version_id == version_id,
                    Document.dataset_id == dataset_id,
                    Document.is_active.is_(True),
                )
            ).one_or_none()
            if row is None:
                raise ValueError(
                    f"Version '{version_id}' does not belong to an active document in dataset "
                    f"'{dataset_id}'."
                )
            return [(row[0], row[1])]

        rows = self.session.execute(
            select(Document, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.document_id == Document.document_id)
            .where(
                Document.dataset_id == dataset_id,
                Document.is_active.is_(True),
                _is_latest_version(),
            )
            .order_by(Document.source_id.asc())
        ).all()
        return [(document, version) for document, version in rows]

    def get_parsed_document(
        self,
        version_id: uuid.UUID,
        parser_name: str,
        parser_version: str,
        parser_config_hash: str,
    ) -> ParsedDocumentRecord | None:
        """Look up the current parse output by version and exact parser configuration."""
        return self.session.scalars(
            select(ParsedDocumentRecord).where(
                ParsedDocumentRecord.version_id == version_id,
                ParsedDocumentRecord.parser_name == parser_name,
                ParsedDocumentRecord.parser_version == parser_version,
                ParsedDocumentRecord.parser_config_hash == parser_config_hash,
                ParsedDocumentRecord.is_current.is_(True),
            )
        ).one_or_none()

    def save_parsed_document(
        self,
        version_id: uuid.UUID,
        parsed: ParsedDocument,
        *,
        supersedes: ParsedDocumentRecord | None = None,
    ) -> ParsedDocumentRecord:
        """Persist an attempt and its blocks without replacing a previous attempt's data."""
        if parsed.version_id is not None and parsed.version_id != version_id:
            raise ValueError("ParsedDocument.version_id does not match the target version_id.")
        if supersedes is not None:
            profile = (
                version_id,
                parsed.parser_name,
                parsed.parser_version,
                parsed.parser_config_hash,
            )
            previous_profile = (
                supersedes.version_id,
                supersedes.parser_name,
                supersedes.parser_version,
                supersedes.parser_config_hash,
            )
            if not supersedes.is_current or previous_profile != profile:
                raise ValueError("A retry must supersede the current attempt for the same profile.")
            supersedes.is_current = False
            self.session.flush()

        record = ParsedDocumentRecord(
            version_id=version_id,
            parser_name=parsed.parser_name,
            parser_version=parsed.parser_version,
            parser_config_hash=parsed.parser_config_hash,
            detected_format=parsed.detected_format,
            status=parsed.status.value,
            duration_ms=parsed.duration_ms,
            visual_limitations=[
                limitation.model_dump(mode="json") for limitation in parsed.visual_limitations
            ],
            error_message=parsed.error_message,
        )
        self.session.add(record)
        self.session.flush()

        for block in parsed.blocks:
            self.session.add(
                ParsedBlockRecord(
                    parsed_document_id=record.parsed_document_id,
                    block_index=block.block_index,
                    block_type=block.block_type.value,
                    page_number=block.page_number,
                    source_ref=block.source_ref,
                    visual_status=block.visual_status.value,
                    raw_text=block.raw_text,
                    block_metadata=dict(block.metadata),
                )
            )
        if parsed.blocks:
            self.session.flush()

        return record

    def get_parsed_blocks(self, parsed_document_id: uuid.UUID) -> list[ParsedBlockRecord]:
        """Return all raw blocks for a parsed document ordered by ``block_index``."""
        return list(
            self.session.scalars(
                select(ParsedBlockRecord)
                .where(ParsedBlockRecord.parsed_document_id == parsed_document_id)
                .order_by(ParsedBlockRecord.block_index.asc())
            )
        )

    def count_parsed_blocks(self, parsed_document_id: uuid.UUID) -> int:
        """Return the number of raw blocks persisted for a parsed document."""
        count = self.session.scalar(
            select(func.count(ParsedBlockRecord.parsed_block_id)).where(
                ParsedBlockRecord.parsed_document_id == parsed_document_id
            )
        )
        return int(count or 0)

    def has_normalized_blocks(
        self,
        parsed_document_id: uuid.UUID,
        normalization_version: str,
    ) -> bool:
        """Check whether normalized blocks already exist for a parsed document and version."""
        return bool(
            self.session.scalar(
                select(
                    select(NormalizedBlockRecord.normalized_block_id)
                    .join(
                        ParsedBlockRecord,
                        NormalizedBlockRecord.parsed_block_id == ParsedBlockRecord.parsed_block_id,
                    )
                    .where(
                        ParsedBlockRecord.parsed_document_id == parsed_document_id,
                        NormalizedBlockRecord.normalization_version == normalization_version,
                    )
                    .exists()
                )
            )
        )

    def save_normalized_blocks(
        self,
        parsed_document_id: uuid.UUID,
        normalized_blocks: Sequence[NormalizedBlock],
    ) -> list[NormalizedBlockRecord]:
        """Persist normalized blocks aligned 1-to-1 with a parsed document's raw blocks."""
        if self.session.get(ParsedDocumentRecord, parsed_document_id) is None:
            raise ValueError(f"Parsed document '{parsed_document_id}' does not exist.")

        parsed_blocks = self.get_parsed_blocks(parsed_document_id)
        parsed_by_index = {block.block_index: block for block in parsed_blocks}

        if len(normalized_blocks) != len(parsed_blocks):
            raise ValueError(
                f"Normalized block count ({len(normalized_blocks)}) does not match "
                f"parsed block count ({len(parsed_blocks)})."
            )

        if not normalized_blocks:
            return []

        normalized_by_index: dict[int, NormalizedBlock] = {}
        normalization_versions: set[str] = set()
        for item in normalized_blocks:
            if item.block_index in normalized_by_index:
                raise ValueError(f"Duplicate normalized block_index {item.block_index}.")
            parsed_block = parsed_by_index.get(item.block_index)
            if parsed_block is None:
                raise ValueError(
                    f"Normalized block_index {item.block_index} does not exist on parsed document "
                    f"'{parsed_document_id}'."
                )
            if item.raw_text != parsed_block.raw_text:
                raise ValueError(
                    f"Normalized block_index {item.block_index} raw_text does not match "
                    "persisted parsed block raw_text."
                )
            normalized_by_index[item.block_index] = item
            normalization_versions.add(item.normalization_version)

        if len(normalization_versions) > 1:
            raise ValueError(
                "All normalized blocks in a batch must share one normalization_version."
            )

        records: list[NormalizedBlockRecord] = []
        for parsed_block in parsed_blocks:
            normalized = normalized_by_index[parsed_block.block_index]
            record = NormalizedBlockRecord(
                parsed_block_id=parsed_block.parsed_block_id,
                normalization_version=normalized.normalization_version,
                normalized_text=normalized.normalized_text,
                span_map=[span.model_dump(mode="json") for span in normalized.span_map],
                warnings=list(normalized.warnings),
            )
            self.session.add(record)
            records.append(record)

        self.session.flush()
        return records

    def get_normalized_blocks(
        self,
        parsed_document_id: uuid.UUID,
        normalization_version: str,
    ) -> list[NormalizedBlockRecord]:
        """Return normalized blocks for a parsed document ordered by ``block_index``."""
        return list(
            self.session.scalars(
                select(NormalizedBlockRecord)
                .join(
                    ParsedBlockRecord,
                    NormalizedBlockRecord.parsed_block_id == ParsedBlockRecord.parsed_block_id,
                )
                .options(contains_eager(NormalizedBlockRecord.parsed_block))
                .where(
                    ParsedBlockRecord.parsed_document_id == parsed_document_id,
                    NormalizedBlockRecord.normalization_version == normalization_version,
                )
                .order_by(ParsedBlockRecord.block_index.asc())
            )
        )

    def get_current_assessment(
        self,
        parsed_document_id: uuid.UUID,
        normalization_version: str,
    ) -> DocumentQualityAssessmentRecord | None:
        """Return the active quality assessment for a parsed document and normalization version."""
        return self.session.scalars(
            select(DocumentQualityAssessmentRecord).where(
                DocumentQualityAssessmentRecord.parsed_document_id == parsed_document_id,
                DocumentQualityAssessmentRecord.normalization_version == normalization_version,
                DocumentQualityAssessmentRecord.is_current.is_(True),
            )
        ).one_or_none()

    def list_assessment_history(
        self,
        parsed_document_id: uuid.UUID,
        normalization_version: str,
    ) -> list[DocumentQualityAssessmentRecord]:
        """Return all quality assessments ordered oldest-to-newest along the parent chain."""
        rows = list(
            self.session.scalars(
                select(DocumentQualityAssessmentRecord).where(
                    DocumentQualityAssessmentRecord.parsed_document_id == parsed_document_id,
                    DocumentQualityAssessmentRecord.normalization_version == normalization_version,
                )
            )
        )
        if len(rows) <= 1:
            return rows

        def _fallback_key(row: DocumentQualityAssessmentRecord) -> tuple[datetime, uuid.UUID]:
            return (row.created_at, row.assessment_id)

        by_id = {row.assessment_id: row for row in rows}
        children: dict[uuid.UUID | None, list[DocumentQualityAssessmentRecord]] = defaultdict(list)
        for row in rows:
            parent_key = row.parent_assessment_id if row.parent_assessment_id in by_id else None
            children[parent_key].append(row)
        for bucket in children.values():
            bucket.sort(key=_fallback_key)

        ordered: list[DocumentQualityAssessmentRecord] = []
        visited: set[uuid.UUID] = set()
        stack: list[DocumentQualityAssessmentRecord] = list(reversed(children[None]))
        while stack:
            node = stack.pop()
            if node.assessment_id in visited:
                continue
            visited.add(node.assessment_id)
            ordered.append(node)
            stack.extend(reversed(children.get(node.assessment_id, [])))

        if len(ordered) < len(rows):
            remaining = [row for row in rows if row.assessment_id not in visited]
            remaining.sort(key=_fallback_key)
            ordered.extend(remaining)
        return ordered

    def save_quality_assessment(
        self,
        parsed_document_id: uuid.UUID,
        assessment: DocumentQualityAssessment,
    ) -> DocumentQualityAssessmentRecord:
        """Append a new current quality assessment while preserving prior history."""
        if self.session.get(ParsedDocumentRecord, parsed_document_id) is None:
            raise ValueError(f"Parsed document '{parsed_document_id}' does not exist.")

        quality_config_hash = (assessment.quality_config_hash or "").strip()
        if not quality_config_hash:
            raise ValueError("quality_config_hash must be a non-blank string.")

        current = self.get_current_assessment(
            parsed_document_id,
            assessment.normalization_version,
        )

        if assessment.parent_assessment_id is not None:
            parent = self.session.get(
                DocumentQualityAssessmentRecord,
                assessment.parent_assessment_id,
            )
            if (
                parent is None
                or parent.parsed_document_id != parsed_document_id
                or parent.normalization_version != assessment.normalization_version
                or not parent.is_current
            ):
                raise ValueError(
                    "parent_assessment_id must reference the current assessment for the same "
                    "parsed document and normalization version."
                )

        if current is not None:
            if assessment.parent_assessment_id != current.assessment_id:
                raise ValueError(
                    "Replacing an existing current assessment requires parent_assessment_id "
                    "to match the current assessment_id."
                )
            if assessment.review_reason is None or not assessment.review_reason.strip():
                raise ValueError(
                    "Replacing an existing current assessment requires a non-blank review_reason."
                )
            current.is_current = False
            # Flush first so the partial unique index on is_current = true never collides.
            self.session.flush()

        record = DocumentQualityAssessmentRecord(
            parsed_document_id=parsed_document_id,
            normalization_version=assessment.normalization_version,
            quality_config_hash=quality_config_hash,
            decision=assessment.decision.value,
            findings=[finding.model_dump(mode="json") for finding in assessment.findings],
            review_reason=assessment.review_reason,
            parent_assessment_id=assessment.parent_assessment_id,
            is_current=True,
        )
        self.session.add(record)
        self.session.flush()
        return record

    def list_passed_versions(
        self,
        dataset_id: str,
        *,
        parser_name: str,
        parser_version: str,
        parser_config_hash: str,
        normalization_version: str,
        quality_config_hash: str | None = None,
        version_id: uuid.UUID | None = None,
    ) -> list[tuple[Document, DocumentVersion, ParsedDocumentRecord]]:
        """Return active latest versions whose current parse attempt is assessed ``PASS``."""
        conditions = [
            Document.dataset_id == dataset_id,
            Document.is_active.is_(True),
            _is_latest_version(),
            ParsedDocumentRecord.parser_name == parser_name,
            ParsedDocumentRecord.parser_version == parser_version,
            ParsedDocumentRecord.parser_config_hash == parser_config_hash,
            ParsedDocumentRecord.is_current.is_(True),
            DocumentQualityAssessmentRecord.normalization_version == normalization_version,
            DocumentQualityAssessmentRecord.is_current.is_(True),
            DocumentQualityAssessmentRecord.decision == QualityDecision.PASS.value,
        ]
        if quality_config_hash is not None:
            conditions.append(
                DocumentQualityAssessmentRecord.quality_config_hash == quality_config_hash
            )
        if version_id is not None:
            conditions.append(DocumentVersion.version_id == version_id)

        rows = self.session.execute(
            select(Document, DocumentVersion, ParsedDocumentRecord)
            .join(DocumentVersion, DocumentVersion.document_id == Document.document_id)
            .join(
                ParsedDocumentRecord,
                ParsedDocumentRecord.version_id == DocumentVersion.version_id,
            )
            .join(
                DocumentQualityAssessmentRecord,
                DocumentQualityAssessmentRecord.parsed_document_id
                == ParsedDocumentRecord.parsed_document_id,
            )
            .where(*conditions)
            .order_by(Document.source_id.asc())
        ).all()
        return [(document, version, parsed_doc) for document, version, parsed_doc in rows]

    def chunk_ineligible_reason(
        self,
        dataset_id: str,
        version_id: uuid.UUID,
        *,
        parser_name: str,
        parser_version: str,
        parser_config_hash: str,
        normalization_version: str,
        quality_config_hash: str,
    ) -> str:
        """Explain why an item was excluded by ``list_passed_versions``."""
        active_version = self.session.scalar(
            select(DocumentVersion.version_id)
            .join(Document, Document.document_id == DocumentVersion.document_id)
            .where(
                DocumentVersion.version_id == version_id,
                Document.dataset_id == dataset_id,
                Document.is_active.is_(True),
                _is_latest_version(),
            )
        )
        if active_version is None:
            return "version_not_active_latest"

        parsed = self.get_parsed_document(
            version_id, parser_name, parser_version, parser_config_hash
        )
        if parsed is None:
            has_parse = self.session.scalar(
                select(
                    select(ParsedDocumentRecord.parsed_document_id)
                    .where(ParsedDocumentRecord.version_id == version_id)
                    .exists()
                )
            )
            return "parser_profile_mismatch" if has_parse else "not_prepared"

        assessment = self.get_current_assessment(parsed.parsed_document_id, normalization_version)
        if assessment is None:
            return "normalization_missing"
        if assessment.quality_config_hash != quality_config_hash:
            return "quality_profile_mismatch"
        return f"quality_{assessment.decision.lower()}"
