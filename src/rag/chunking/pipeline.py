"""Chunk the current PASS versions of one dataset."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from importlib.metadata import version
from time import perf_counter
from typing import Literal
from uuid import UUID

from sqlalchemy import Engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from tokenizers import Tokenizer

from rag.chunking.split import ALGORITHM_VERSION, SourceBlock, split_document
from rag.core.config import DatasetPipelineConfig
from rag.core.database import create_session_factory, session_scope
from rag.models import Chunk, ChunkSet, Dataset
from rag.parsing.parser import PARSER_NAME, get_parser_version
from rag.parsing.repository import ParsingRepository
from rag.parsing.schemas import SpanMapping

_TRY_LOCK = text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))")


@dataclass
class ChunkItem:
    version_id: str
    status: Literal["created", "reused", "ineligible", "failed"]
    chunk_set_id: str | None = None
    chunk_ids: list[str] = field(default_factory=list)
    error: str | None = None
    reason: str | None = None


def chunk_dataset(
    config: DatasetPipelineConfig, engine: Engine, *, version_id: UUID | None = None
) -> dict:
    """Create or reuse chunk sets, committing eligible versions independently."""
    options = config.chunking
    if options is None:
        raise ValueError("A chunking section is required.")
    started = perf_counter()
    try:
        artifact = options.tokenizer_path.read_bytes()
        tokenizer = Tokenizer.from_buffer(artifact)
    except Exception:
        raise ValueError("Cannot load local tokenizer.json.") from None
    tokenizer.no_padding()
    tokenizer.no_truncation()
    if len(tokenizer.encode(options.document_prefix).ids) >= options.encoder_max_tokens:
        raise ValueError("Encoder budget has no room for content after prefix and special tokens.")
    parameters = options.model_dump(mode="json", exclude={"tokenizer_path"})
    parameters.update(
        algorithm_version=ALGORITHM_VERSION,
        tokenizer_sha256=hashlib.sha256(artifact).hexdigest(),
        tokenizer_library_version=version("tokenizers"),
    )
    config_hash = hashlib.sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()
    dataset_id = config.dataset.id
    norm_version = config.normalization.rule_version
    preparation_profile = {
        "parser_name": PARSER_NAME,
        "parser_version": get_parser_version(),
        "parser_config_hash": config.parsing.config_hash(),
        "normalization_version": norm_version,
        "quality_config_hash": config.normalization.config_hash(),
    }
    sessions = create_session_factory(engine)
    with session_scope(sessions) as session:
        if session.get(Dataset, dataset_id) is None:
            raise ValueError("Dataset is not registered. Ingest and prepare it first.")
        targets = (
            [version_id]
            if version_id is not None
            else [
                version_row.version_id
                for _, version_row in ParsingRepository(session).list_active_latest_versions(
                    dataset_id
                )
            ]
        )

    items: list[ChunkItem] = []
    for target in targets:
        try:
            with session_scope(sessions) as session:
                # Match the ingestion and preparation session locks until this version commits.
                for key in (dataset_id, f"prepare:{dataset_id}"):
                    if not session.scalar(_TRY_LOCK, {"key": key}):
                        raise ValueError("Another writer is active for this dataset.")
                repo = ParsingRepository(session)
                eligible = repo.list_passed_versions(
                    dataset_id, version_id=target, **preparation_profile
                )
                if not eligible:
                    reason = repo.chunk_ineligible_reason(dataset_id, target, **preparation_profile)
                    items.append(ChunkItem(str(target), "ineligible", reason=reason))
                    continue
                _, _, parsed = eligible[0]
                chunk_set = session.scalar(
                    select(ChunkSet).where(
                        ChunkSet.parsed_document_id == parsed.parsed_document_id,
                        ChunkSet.normalization_version == norm_version,
                        ChunkSet.config_hash == config_hash,
                    )
                )
                if chunk_set is None:
                    assessment = repo.get_current_assessment(
                        parsed.parsed_document_id, norm_version
                    )
                    if assessment is None:
                        raise ValueError("Current PASS assessment is missing.")
                    rows = repo.get_normalized_blocks(parsed.parsed_document_id, norm_version)
                    if len(rows) != repo.count_parsed_blocks(parsed.parsed_document_id):
                        raise ValueError("Normalized blocks are incomplete.")
                    drafts = split_document(
                        [
                            SourceBlock(
                                str(row.parsed_block_id),
                                row.normalized_text,
                                [SpanMapping.model_validate(span) for span in row.span_map],
                                row.parsed_block.page_number,
                                row.parsed_block.source_ref,
                            )
                            for row in rows
                        ],
                        options,
                        tokenizer,
                    )
                    chunk_set = ChunkSet(
                        version_id=target,
                        parsed_document_id=parsed.parsed_document_id,
                        assessment_id=assessment.assessment_id,
                        normalization_version=norm_version,
                        config_hash=config_hash,
                        configuration=parameters,
                    )
                    session.add(chunk_set)
                    session.flush()
                    chunks = [
                        Chunk(
                            chunk_set_id=chunk_set.chunk_set_id,
                            version_id=target,
                            chunk_index=index,
                            content=draft.content,
                            token_count=draft.token_count,
                            encoder_token_count=draft.encoder_token_count,
                            source_spans=[asdict(span) for span in draft.source_spans],
                        )
                        for index, draft in enumerate(drafts)
                    ]
                    session.add_all(chunks)
                    session.flush()
                    chunk_ids = [row.chunk_id for row in chunks]
                    status = "created"
                else:
                    chunk_ids = list(
                        session.scalars(
                            select(Chunk.chunk_id)
                            .where(Chunk.chunk_set_id == chunk_set.chunk_set_id)
                            .order_by(Chunk.chunk_index)
                        )
                    )
                    status = "reused"
                item = ChunkItem(
                    str(target), status, str(chunk_set.chunk_set_id), list(map(str, chunk_ids))
                )
            items.append(item)
        except (ValueError, SQLAlchemyError) as exc:
            reason = str(exc) if type(exc) is ValueError else type(exc).__name__
            items.append(ChunkItem(str(target), "failed", error=reason))
    return {
        "dataset_id": dataset_id,
        "configuration": parameters,
        "items": [asdict(item) for item in items],
        "created": sum(item.status == "created" for item in items),
        "reused": sum(item.status == "reused" for item in items),
        "ineligible": sum(item.status == "ineligible" for item in items),
        "failed": sum(item.status == "failed" for item in items),
        "chunk_count": sum(len(item.chunk_ids) for item in items),
        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
    }
