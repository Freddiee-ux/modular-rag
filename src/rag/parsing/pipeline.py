"""Idempotent, crash-safe preparation pipeline for parsing, normalization, and quality gates."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rag.core.config import DatasetPipelineConfig, ImageProcessingMode, get_project_root
from rag.ingestion.storage import LocalRawStorage
from rag.models import (
    NormalizedBlockRecord,
    ParsedBlockRecord,
    ParsedDocumentRecord,
)
from rag.parsing.normalization import normalize_blocks
from rag.parsing.parser import (
    PARSER_NAME,
    build_docling_converter,
    get_parser_version,
    parse_document,
)
from rag.parsing.quality import assess_document_quality, revalidate_assessment
from rag.parsing.repository import ParsingRepository
from rag.parsing.schemas import (
    OCR_FAILURE_REASON,
    VLM_FAILURE_REASON,
    BlockType,
    NormalizedBlock,
    ParsedBlock,
    ParsedDocument,
    ParseStatus,
    PreparationItemResult,
    PreparationReport,
    QualityDecision,
    SpanMapping,
    VisualLimitation,
    VisualStatus,
)

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter

logger = logging.getLogger(__name__)

_TRY_LOCK = text("SELECT pg_try_advisory_lock(hashtextextended(:lock_key, 0))")
_UNLOCK = text("SELECT pg_advisory_unlock(hashtextextended(:lock_key, 0))")


@dataclass(frozen=True)
class _TargetVersion:
    document_id: uuid.UUID
    version_id: uuid.UUID
    source_id: str
    storage_path: str
    content_hash: str
    file_type: str


class _ConverterInitError(Exception):
    """Internal wrapper that keeps converter setup errors outside per-item isolation."""


def _reconstruct_parsed_document(
    record: ParsedDocumentRecord,
    block_records: Sequence[ParsedBlockRecord],
) -> ParsedDocument:
    blocks = [
        ParsedBlock(
            block_index=row.block_index,
            block_type=BlockType(row.block_type),
            raw_text=row.raw_text,
            page_number=row.page_number,
            source_ref=row.source_ref,
            visual_status=VisualStatus(row.visual_status),
            metadata=dict(row.block_metadata),
        )
        for row in block_records
    ]
    limitations = [VisualLimitation.model_validate(item) for item in record.visual_limitations]
    return ParsedDocument(
        version_id=record.version_id,
        parser_name=record.parser_name,
        parser_version=record.parser_version,
        parser_config_hash=record.parser_config_hash,
        detected_format=record.detected_format,
        status=ParseStatus(record.status),
        duration_ms=record.duration_ms,
        blocks=blocks,
        visual_limitations=limitations,
        error_message=record.error_message,
    )


def _reconstruct_normalized_blocks(
    block_records: Sequence[ParsedBlockRecord],
    normalized_records: Sequence[NormalizedBlockRecord],
) -> list[NormalizedBlock]:
    normalized_by_parsed_id = {record.parsed_block_id: record for record in normalized_records}
    if len(normalized_by_parsed_id) != len(block_records):
        raise ValueError("Normalized blocks are incomplete for the parsed document.")

    blocks: list[NormalizedBlock] = []
    for parsed_row in block_records:
        norm_row = normalized_by_parsed_id.get(parsed_row.parsed_block_id)
        if norm_row is None:
            raise ValueError(
                f"Missing normalized block for parsed block index {parsed_row.block_index}."
            )
        metadata = dict(parsed_row.block_metadata)
        visual_status = VisualStatus(parsed_row.visual_status)
        if visual_status != VisualStatus.NOT_APPLICABLE:
            metadata["visual_status"] = visual_status.value
        blocks.append(
            NormalizedBlock(
                block_index=parsed_row.block_index,
                block_type=BlockType(parsed_row.block_type),
                page_number=parsed_row.page_number,
                source_ref=parsed_row.source_ref,
                normalization_version=norm_row.normalization_version,
                raw_text=parsed_row.raw_text,
                normalized_text=norm_row.normalized_text,
                span_map=[SpanMapping.model_validate(span) for span in norm_row.span_map],
                warnings=list(norm_row.warnings),
                metadata=metadata,
            )
        )
    return blocks


class PreparationPipeline:
    """Coordinate parsing, normalization, and quality gates for one dataset."""

    def __init__(
        self,
        config: DatasetPipelineConfig,
        engine: Engine,
        *,
        vlm_api_key: SecretStr | str | None = None,
    ) -> None:
        self.config = config
        self.engine = engine
        self._vlm_api_key = vlm_api_key

    def _vlm_cache_dir(self) -> Path | None:
        if self.config.parsing.image_mode != ImageProcessingMode.VLM:
            return None
        return get_project_root() / "data" / "parsed" / "cache" / self.config.dataset.id

    def prepare_dataset(
        self,
        dataset_id: str,
        *,
        version_id: uuid.UUID | None = None,
    ) -> PreparationReport:
        """Prepare active latest document versions (or one specific active version)."""
        self._validate_runtime(dataset_id)
        parser_name = PARSER_NAME
        parser_version = get_parser_version()
        parser_config_hash = self.config.parsing.config_hash()
        normalization_version = self.config.normalization.rule_version
        quality_config_hash = self.config.normalization.config_hash()
        storage = LocalRawStorage(self.config.storage.raw_path)

        items: list[PreparationItemResult] = []
        converter: DocumentConverter | None = None

        def get_converter() -> DocumentConverter:
            nonlocal converter
            if converter is None:
                try:
                    converter = build_docling_converter(
                        self.config.parsing, vlm_api_key=self._vlm_api_key
                    )
                except Exception as exc:
                    raise _ConverterInitError from exc
            return converter

        with self._locked_session(dataset_id) as session:
            repo = ParsingRepository(session)
            targets = [
                _TargetVersion(
                    document_id=document.document_id,
                    version_id=version.version_id,
                    source_id=document.source_id,
                    storage_path=version.storage_path,
                    content_hash=version.content_hash,
                    file_type=version.file_type,
                )
                for document, version in repo.list_active_latest_versions(
                    dataset_id, version_id=version_id
                )
            ]
            try:
                for target in targets:
                    item = self._prepare_version(
                        repo=repo,
                        session=session,
                        storage=storage,
                        target=target,
                        parser_name=parser_name,
                        parser_version=parser_version,
                        parser_config_hash=parser_config_hash,
                        normalization_version=normalization_version,
                        quality_config_hash=quality_config_hash,
                        get_converter=get_converter,
                    )
                    items.append(item)
            except _ConverterInitError as exc:
                assert exc.__cause__ is not None
                raise exc.__cause__ from None

        return PreparationReport(
            dataset_id=dataset_id,
            parser_name=parser_name,
            parser_version=parser_version,
            parser_config_hash=parser_config_hash,
            normalization_version=normalization_version,
            processed=sum(1 for item in items if not item.skipped),
            skipped=sum(1 for item in items if item.skipped),
            passed=sum(1 for item in items if item.quality_decision == QualityDecision.PASS),
            review=sum(1 for item in items if item.quality_decision == QualityDecision.REVIEW),
            failed=sum(1 for item in items if item.quality_decision == QualityDecision.FAILED),
            visual_limitations_total=sum(item.visual_limitations_count for item in items),
            items=items,
        )

    def revalidate_version(
        self,
        dataset_id: str,
        version_id: uuid.UUID,
        *,
        reason: str,
        approve_review: bool = False,
    ) -> PreparationItemResult:
        """Rerun quality checks for an already prepared version and append audit history."""
        self._validate_runtime(dataset_id)
        if not reason.strip():
            raise ValueError("A non-blank review reason is required.")

        parser_name = PARSER_NAME
        parser_version = get_parser_version()
        parser_config_hash = self.config.parsing.config_hash()
        normalization_version = self.config.normalization.rule_version

        with self._locked_session(dataset_id) as session:
            repo = ParsingRepository(session)
            [(document, version)] = repo.list_active_latest_versions(
                dataset_id, version_id=version_id
            )
            existing_parsed = repo.get_parsed_document(
                version.version_id,
                parser_name,
                parser_version,
                parser_config_hash,
            )
            if existing_parsed is None:
                raise ValueError(
                    f"Version '{version_id}' has not been prepared with the current parser "
                    "configuration."
                )

            current_assessment = repo.get_current_assessment(
                existing_parsed.parsed_document_id,
                normalization_version,
            )
            if current_assessment is None:
                raise ValueError(
                    f"Version '{version_id}' has no current quality assessment for normalization "
                    f"'{normalization_version}'."
                )

            block_records = repo.get_parsed_blocks(existing_parsed.parsed_document_id)
            parsed_doc = _reconstruct_parsed_document(existing_parsed, block_records)
            norm_records = repo.get_normalized_blocks(
                existing_parsed.parsed_document_id,
                normalization_version,
            )
            normalized_blocks = _reconstruct_normalized_blocks(block_records, norm_records)

            new_assessment = revalidate_assessment(
                current_assessment.assessment_id,
                QualityDecision(current_assessment.decision),
                parsed_doc,
                normalized_blocks,
                reason=reason,
                config=self.config.normalization,
                approve_review=approve_review,
            )
            repo.save_quality_assessment(existing_parsed.parsed_document_id, new_assessment)
            session.commit()

            return PreparationItemResult(
                version_id=version.version_id,
                document_id=document.document_id,
                source_id=document.source_id,
                parse_status=parsed_doc.status,
                quality_decision=new_assessment.decision,
                skipped=False,
                block_count=len(parsed_doc.blocks),
                visual_limitations_count=len(parsed_doc.visual_limitations),
                error_message=parsed_doc.error_message,
            )

    def _validate_runtime(self, dataset_id: str) -> None:
        if dataset_id != self.config.dataset.id:
            raise ValueError("Dataset ID does not match the preparation configuration.")
        self.config.parsing.validate_processing_policy(vlm_api_key=self._vlm_api_key)

    @contextmanager
    def _locked_session(self, dataset_id: str) -> Iterator[Session]:
        with (
            self.engine.connect() as connection,
            Session(bind=connection, expire_on_commit=False) as session,
        ):
            parameters = {"lock_key": f"prepare:{dataset_id}"}
            try:
                acquired = session.scalar(_TRY_LOCK, parameters)
            except SQLAlchemyError:
                connection.invalidate()
                raise
            if not acquired:
                raise ValueError(f"Preparation is already running for dataset '{dataset_id}'.")
            try:
                yield session
            finally:
                try:
                    session.rollback()
                    if not connection.invalidated:
                        session.execute(_UNLOCK, parameters)
                        session.rollback()
                except SQLAlchemyError as exc:
                    connection.invalidate()
                    logger.error(
                        "Cannot release preparation lock for %s (%s)",
                        dataset_id,
                        type(exc).__name__,
                    )

    def _prepare_version(
        self,
        *,
        repo: ParsingRepository,
        session: Session,
        storage: LocalRawStorage,
        target: _TargetVersion,
        parser_name: str,
        parser_version: str,
        parser_config_hash: str,
        normalization_version: str,
        quality_config_hash: str,
        get_converter: Callable[[], DocumentConverter],
    ) -> PreparationItemResult:
        try:
            existing_parsed = repo.get_parsed_document(
                target.version_id,
                parser_name,
                parser_version,
                parser_config_hash,
            )
            parent_assessment_id: uuid.UUID | None = None
            review_reason: str | None = None
            normalized: list[NormalizedBlock] | None = None

            if existing_parsed is not None and not (
                existing_parsed.status == ParseStatus.FAILED
                or any(
                    gap["reason"] in (OCR_FAILURE_REASON, VLM_FAILURE_REASON)
                    for gap in existing_parsed.visual_limitations
                )
            ):
                parsed_document_id = existing_parsed.parsed_document_id
                current_assessment = repo.get_current_assessment(
                    parsed_document_id,
                    normalization_version,
                )
                if (
                    current_assessment is not None
                    and current_assessment.quality_config_hash == quality_config_hash
                ):
                    return PreparationItemResult(
                        version_id=target.version_id,
                        document_id=target.document_id,
                        source_id=target.source_id,
                        parse_status=ParseStatus(existing_parsed.status),
                        quality_decision=QualityDecision(current_assessment.decision),
                        skipped=True,
                        block_count=repo.count_parsed_blocks(parsed_document_id),
                        visual_limitations_count=len(existing_parsed.visual_limitations),
                        error_message=existing_parsed.error_message,
                    )

                block_records = repo.get_parsed_blocks(parsed_document_id)
                parsed_doc = _reconstruct_parsed_document(existing_parsed, block_records)
                norm_records = repo.get_normalized_blocks(
                    parsed_document_id,
                    normalization_version,
                )
                if norm_records:
                    normalized = _reconstruct_normalized_blocks(block_records, norm_records)
                if current_assessment is not None:
                    parent_assessment_id = current_assessment.assessment_id
                    review_reason = "quality_config_changed"
            else:
                try:
                    raw_path = storage.get_document_path(target.storage_path)
                except (OSError, ValueError):
                    return PreparationItemResult(
                        version_id=target.version_id,
                        document_id=target.document_id,
                        source_id=target.source_id,
                        parse_status=ParseStatus.FAILED,
                        quality_decision=QualityDecision.FAILED,
                        skipped=False,
                        block_count=0,
                        visual_limitations_count=0,
                        error_message="Managed raw file unavailable or invalid.",
                    )

                parsed_doc = parse_document(
                    raw_path,
                    config=self.config.parsing,
                    version_id=target.version_id,
                    expected_hash=target.content_hash,
                    converter=get_converter(),
                    vlm_api_key=self._vlm_api_key,
                    vlm_cache_dir=self._vlm_cache_dir(),
                )
                parsed_record = repo.save_parsed_document(
                    target.version_id, parsed_doc, supersedes=existing_parsed
                )
                parsed_document_id = parsed_record.parsed_document_id

            if normalized is None:
                normalized = normalize_blocks(
                    parsed_doc.blocks,
                    config=self.config.normalization,
                )
                repo.save_normalized_blocks(parsed_document_id, normalized)

            assessment = assess_document_quality(
                parsed_doc,
                normalized,
                config=self.config.normalization,
                parent_assessment_id=parent_assessment_id,
                review_reason=review_reason,
            )
            repo.save_quality_assessment(parsed_document_id, assessment)
            session.commit()

            return PreparationItemResult(
                version_id=target.version_id,
                document_id=target.document_id,
                source_id=target.source_id,
                parse_status=parsed_doc.status,
                quality_decision=assessment.decision,
                skipped=False,
                block_count=len(parsed_doc.blocks),
                visual_limitations_count=len(parsed_doc.visual_limitations),
                error_message=parsed_doc.error_message,
            )
        except (OSError, ValueError, SQLAlchemyError) as exc:
            session.rollback()
            if self._connection_lost(session):
                raise
            logger.error(
                "Preparation failed for document %s version %s (%s)",
                target.document_id,
                target.version_id,
                type(exc).__name__,
            )
            return PreparationItemResult(
                version_id=target.version_id,
                document_id=target.document_id,
                source_id=target.source_id,
                parse_status=ParseStatus.FAILED,
                quality_decision=QualityDecision.FAILED,
                skipped=False,
                block_count=0,
                visual_limitations_count=0,
                error_message=f"Preparation failed ({type(exc).__name__}).",
            )

    @staticmethod
    def _connection_lost(session: Session) -> bool:
        bind = session.get_bind()
        return bool(getattr(bind, "invalidated", False))
