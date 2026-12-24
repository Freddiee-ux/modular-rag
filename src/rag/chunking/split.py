"""Token-bounded slices with provenance back to parsed blocks."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from tokenizers import Tokenizer

from rag.core.config import ChunkingConfig
from rag.parsing.normalization import map_norm_span_to_raw
from rag.parsing.schemas import SpanMapping

ALGORITHM_VERSION = "chunk-v1"


@dataclass(frozen=True)
class SourceBlock:
    parsed_block_id: str
    normalized_text: str
    span_map: Sequence[SpanMapping]
    page_number: int | None
    source_ref: str


@dataclass(frozen=True)
class SourceSpan:
    parsed_block_id: str
    norm_start: int
    norm_end: int
    raw_start: int
    raw_end: int
    page_number: int | None
    source_ref: str


@dataclass(frozen=True)
class ChunkDraft:
    content: str
    token_count: int
    encoder_token_count: int
    source_spans: list[SourceSpan]


def split_document(
    blocks: Sequence[SourceBlock], config: ChunkingConfig, tokenizer: Tokenizer
) -> list[ChunkDraft]:
    """Split a single version without discarding any normalized block text."""
    parts = []
    layout = []
    paragraph_ends = []
    cursor = 0
    for block in blocks:
        if block.normalized_text:
            end = cursor + len(block.normalized_text)
            layout.append((cursor, end, block))
            parts.append(block.normalized_text)
            paragraph_ends.extend(
                cursor + match.start()
                for match in re.finditer(r"\n[^\S\n]*\n", block.normalized_text)
            )
            cursor = end + 2
    text = "\n\n".join(parts)
    if not text:
        raise ValueError("No normalized text available for chunking.")

    encoding = tokenizer.encode(text, add_special_tokens=False)
    if not encoding.ids:
        raise ValueError("Tokenizer did not produce any content tokens.")
    offsets = sorted({end for start, end in encoding.offsets if start < end})
    if not offsets:
        raise ValueError("Tokenizer did not produce usable character offsets.")
    offsets[-1] = len(text)
    offsets.insert(0, 0)
    block_ends = [end for _, end, _ in layout]

    def fit(start: int, end: int) -> ChunkDraft | None:
        content = text[start:end]
        tokens = len(tokenizer.encode(content, add_special_tokens=False).ids)
        if not 0 < tokens <= config.max_tokens:
            return None
        encoder_tokens = len(tokenizer.encode(config.document_prefix + content).ids)
        if encoder_tokens > config.encoder_max_tokens:
            return None
        spans = []
        first = bisect_right(block_ends, start)
        for index in range(first, len(layout)):
            block_start, block_end, block = layout[index]
            if block_start >= end:
                break
            norm_start = max(start, block_start) - block_start
            norm_end = min(end, block_end) - block_start
            raw_start, raw_end = map_norm_span_to_raw(block.span_map, norm_start, norm_end)
            spans.append(
                SourceSpan(
                    block.parsed_block_id,
                    norm_start,
                    norm_end,
                    raw_start,
                    raw_end,
                    block.page_number,
                    block.source_ref,
                )
            )
        return ChunkDraft(content, tokens, encoder_tokens, spans)

    chunks = []
    start = 0
    while start < len(text):
        first = bisect_right(offsets, start)
        limit = min(len(offsets) - 1, first + config.max_tokens - 1)
        for index in range(limit, first - 1, -1):
            end = offsets[index]
            chunk = fit(start, end)
            if chunk is not None:
                break
        else:
            # A token encoded in isolation can expand after a split or after adding a prefix.
            for end in range(offsets[first] - 1, start, -1):
                chunk = fit(start, end)
                if chunk is not None:
                    break
            else:
                raise ValueError("A source span cannot fit the configured token budget.")

        if end < len(text):
            minimum = start + max(1, (end - start) // 2)
            for cuts in (block_ends, paragraph_ends):
                eligible = cuts[bisect_left(cuts, minimum) : bisect_right(cuts, end)]
                for cut in reversed(eligible):
                    candidate = fit(start, cut)
                    if candidate is not None:
                        end, chunk = cut, candidate
                        break
                else:
                    continue
                break
        chunks.append(chunk)
        if end == len(text):
            break
        overlap_start = bisect_left(offsets, end) - config.overlap
        start = end if config.overlap == 0 else min(end, offsets[max(first, overlap_start)])
    return chunks


def evidence_coverage(chunks: Sequence[ChunkDraft], evidence: Sequence[SourceSpan]) -> str:
    """Classify one fact by its required normalized spans within a single version."""
    if not evidence:
        return "missing"
    if any(
        all(
            any(
                span.parsed_block_id == required.parsed_block_id
                and span.norm_start <= required.norm_start
                and required.norm_end <= span.norm_end
                for span in chunk.source_spans
            )
            for required in evidence
        )
        for chunk in chunks
    ):
        return "single"
    for required in evidence:
        cursor = required.norm_start
        intervals = sorted(
            (span.norm_start, span.norm_end)
            for chunk in chunks
            for span in chunk.source_spans
            if span.parsed_block_id == required.parsed_block_id
        )
        for start, end in intervals:
            if start > cursor:
                break
            cursor = max(cursor, end)
        if cursor < required.norm_end:
            return "missing"
    return "union"
