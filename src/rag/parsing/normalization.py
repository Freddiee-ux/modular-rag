"""Controlled NFC normalization with half-open raw character offsets."""

import re
import unicodedata
from collections import defaultdict, deque
from collections.abc import Sequence

from rag.core.config import NormalizationConfig
from rag.parsing.schemas import BlockType, NormalizedBlock, ParsedBlock, SpanMapping, VisualStatus

_TOKEN = re.compile(
    r"(?P<control>[\x00-\x08\x0b\x0c\x0e-\x1f\u200b-\u200d\ufeff]+)"
    r"|(?P<tag></?(?:b|i|em|strong|u|span|br)"
    r"""(?:\s+[\w:-]+\s*=\s*(?:"[^"<]*"|'[^'<]*'|[^\s<>"']+))*\s*/?>)"""
    r"|\r\n?|\n|[ \t\u00a0]+|.",
    re.IGNORECASE | re.ASCII,
)

type _Offset = tuple[int, int]


def _nfc_offsets(text: str, normalized: str, offsets: list[_Offset]) -> list[_Offset]:
    if text == normalized:
        return offsets

    # Canonical ordering never swaps two identical marks. Match their occurrences in order.
    origins: dict[str, deque[_Offset]] = defaultdict(deque)
    for char, offset in zip(text, offsets, strict=True):
        for part in unicodedata.normalize("NFD", char):
            origins[part].append(offset)

    result = []
    for char in normalized:
        parts = [origins[part].popleft() for part in unicodedata.normalize("NFD", char)]
        result.append((min(parts)[0], max(end for _, end in parts)))
    return result


def _coalesce(offsets: list[_Offset]) -> list[SpanMapping]:
    spans = []
    i = 0
    while i < len(offsets):
        start, end = offsets[i]
        j = i + 1
        if end == start + 1:
            while j < len(offsets) and offsets[j] == (end, end + 1):
                end += 1
                j += 1
        spans.append(SpanMapping(norm_start=i, norm_end=j, raw_start=start, raw_end=end))
        i = j
    return spans


def normalize_text_with_spans(
    raw_text: str, *, strip_html: bool = True
) -> tuple[str, list[SpanMapping], list[str]]:
    """Return norm-v1 text, source intervals and one warning per type of removal."""
    chars: list[str] = []
    offsets: list[_Offset] = []
    warnings: dict[str, None] = {}
    for token in _TOKEN.finditer(raw_text):
        char = token.group()
        start, end = token.span()
        if token.lastgroup == "control":
            warnings["Removed invisible or control characters."] = None
            continue
        if token.lastgroup == "tag":
            if not strip_html:
                chars.extend(char)
                offsets.extend((i, i + 1) for i in range(start, end))
                continue
            warnings["Removed inline HTML tags."] = None
            if not char.lower().startswith("<br"):
                continue
            char = "\n"
        if not chars and char.isspace():
            continue
        if char[0] in " \t\u00a0":
            char = " "
            if chars[-1] == " ":
                offsets[-1] = (offsets[-1][0], end)
                continue
        elif char[0] in "\r\n":
            char = "\n"
            if chars[-1] == " ":
                chars.pop()
                offsets.pop()
            if chars[-2:] == ["\n", "\n"]:
                offsets[-1] = (offsets[-1][0], end)
                continue
        chars.append(char)
        offsets.append((start, end))

    while chars and chars[-1].isspace():
        chars.pop()
        offsets.pop()
    text = "".join(chars)
    normalized = unicodedata.normalize("NFC", text)
    return normalized, _coalesce(_nfc_offsets(text, normalized, offsets)), list(warnings)


def map_norm_span_to_raw(
    span_map: Sequence[SpanMapping], norm_start: int, norm_end: int
) -> tuple[int, int]:
    """Enclose all contributing raw characters, including canonically reordered marks."""
    if not 0 <= norm_start < norm_end:
        raise ValueError("Expected a non-empty normalized span.")
    cursor = norm_start
    bounds: list[_Offset] = []
    for span in span_map:
        if span.norm_end <= cursor:
            continue
        if span.norm_start > cursor:
            break
        end = min(norm_end, span.norm_end)
        start_raw, end_raw = span.raw_start, span.raw_end
        if span.norm_end - span.norm_start == end_raw - start_raw:
            start_raw += cursor - span.norm_start
            end_raw -= span.norm_end - end
        bounds.append((start_raw, end_raw))
        cursor = end
        if cursor == norm_end:
            return min(bounds)[0], max(right for _, right in bounds)
    raise ValueError("Normalized span is not covered by the span map.")


def normalize_blocks(
    blocks: Sequence[ParsedBlock], *, config: NormalizationConfig | None = None
) -> list[NormalizedBlock]:
    """Preserve the parser's block order, original text and source locations."""
    config = config or NormalizationConfig()
    result = []
    for block in blocks:
        strip_html = block.block_type != BlockType.CODE and "line_number" not in block.metadata
        text, spans, warnings = normalize_text_with_spans(block.raw_text, strip_html=strip_html)
        metadata = block.metadata.copy()
        if block.visual_status != VisualStatus.NOT_APPLICABLE:
            metadata["visual_status"] = block.visual_status.value
        result.append(
            NormalizedBlock(
                block_index=block.block_index,
                block_type=block.block_type,
                page_number=block.page_number,
                source_ref=block.source_ref,
                raw_text=block.raw_text,
                normalization_version=config.rule_version,
                normalized_text=text,
                span_map=spans,
                warnings=warnings,
                metadata=metadata,
            )
        )
    return result
