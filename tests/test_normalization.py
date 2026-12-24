"""Public normalization and source mapping behavior on synthetic text."""

import pytest

from rag.core.config import NormalizationConfig
from rag.parsing.normalization import (
    map_norm_span_to_raw,
    normalize_blocks,
    normalize_text_with_spans,
)
from rag.parsing.schemas import BlockType, ParsedBlock, SpanMapping, VisualStatus


def test_normalizes_layout_and_markup_without_changing_evidence() -> None:
    raw = (
        "\ufeff \t<b>PENDING</b>\x00\x1f  \r\n \r\r\n\n"
        '<span title="x > 5">Cafe\u0301</span><br/>x < 5 and a < b > c<br>'
        "0,05\t \u00a0-0,05 m³/s  −4 <i>AB-12</i> \r end  \n"
    )
    text, spans, warnings = normalize_text_with_spans(raw)
    assert text == "PENDING\n\nCafé\nx < 5 and a < b > c\n0,05 -0,05 m³/s −4 AB-12\n end"
    assert any("control" in warning for warning in warnings)
    assert any("HTML" in warning for warning in warnings)
    assert normalize_text_with_spans(raw) == (text, spans, warnings)
    for quote in ("PENDING", "0,05", "-0,05 m³/s", "AB-12", "x < 5"):
        start = text.index(quote)
        left, right = map_norm_span_to_raw(spans, start, start + len(quote))
        assert raw[left:right] == quote


def test_every_substring_maps_to_its_exact_raw_bounds() -> None:
    raw = "  <b>Formulir A</b>\r\nAB-\u200b12 \t\u00a0e\u0301!  "
    text, spans, _ = normalize_text_with_spans(raw)
    assert text == "Formulir A\nAB-12 é!"
    pieces = [*"Formulir A", "\r\n", *"AB-12", " \t\u00a0", "e\u0301", "!"]
    expected = []
    cursor = 0
    for piece in pieces:
        start = raw.index(piece, cursor)
        cursor = start + len(piece)
        expected.append((start, cursor))
    assert spans[0] == SpanMapping(norm_start=0, norm_end=10, raw_start=5, raw_end=15)
    assert [i for span in spans for i in range(span.norm_start, span.norm_end)] == list(
        range(len(text))
    )
    for start in range(len(text)):
        for end in range(start + 1, len(text) + 1):
            assert map_norm_span_to_raw(spans, start, end) == (
                expected[start][0],
                expected[end - 1][1],
            )


@pytest.mark.parametrize(
    ("raw", "text", "bounds"),
    [
        ("a\u0315\u0300", "à\u0315", [(0, 3), (1, 2)]),
        ("\u1100\u1161\u11a8", "각", [(0, 3)]),
        ("\u0344", "\u0308\u0301", [(0, 1), (0, 1)]),
        ("a\r\n\r\n\r\nb", "a\n\nb", [(0, 1), (1, 3), (3, 7), (7, 8)]),
        ("a\u200c\u200d\ufeffb", "ab", [(0, 1), (4, 5)]),
    ],
)
def test_non_linear_offsets(raw: str, text: str, bounds: list[tuple[int, int]]) -> None:
    normalized, spans, _ = normalize_text_with_spans(raw)
    assert normalized == text
    assert [map_norm_span_to_raw(spans, i, i + 1) for i in range(len(text))] == bounds
    assert map_norm_span_to_raw(spans, 0, len(text)) == (0, len(raw))


def test_empty_block_and_invalid_quotes() -> None:
    text, spans, warnings = normalize_text_with_spans(" \n\t\x00<b></b>\r")
    assert (text, spans) == ("", [])
    assert warnings
    with pytest.raises(ValueError):
        map_norm_span_to_raw(spans, 0, 1)
    _, spans, _ = normalize_text_with_spans("abc")
    for start, end in [(-1, 1), (2, 2), (2, 1), (0, 4)]:
        with pytest.raises(ValueError):
            map_norm_span_to_raw(spans, start, end)


def test_comparisons_and_unknown_tags_remain_literal() -> None:
    raw = "a < b > c, a <b + d > c, x < 5, <AB-12>"
    text, _, warnings = normalize_text_with_spans(raw)
    assert text == raw
    assert warnings == []


@pytest.mark.parametrize(
    ("kind", "metadata"), [(BlockType.CODE, {}), (BlockType.PARAGRAPH, {"line_number": 1})]
)
def test_literal_markup_preserves_character_offsets(kind: BlockType, metadata: dict) -> None:
    raw = '<span title="x > 5"><b>AB-12</b><br/></span>'
    block = ParsedBlock(
        block_index=0, block_type=kind, raw_text=raw, source_ref="#/texts/0", metadata=metadata
    )
    (result,) = normalize_blocks([block])
    assert result.normalized_text == raw
    assert not result.warnings
    for i in range(len(raw)):
        assert map_norm_span_to_raw(result.span_map, i, i + 1) == (i, i + 1)


def test_block_provenance_and_rule_version_are_preserved_without_mutation() -> None:
    block = ParsedBlock(
        block_index=7,
        block_type=BlockType.IMAGE,
        page_number=3,
        source_ref="#/pictures/1",
        raw_text="  AB-\u200b12 ",
        metadata={"width": 32},
        visual_status=VisualStatus.OCR_EXTRACTED,
    )
    before = block.model_dump()
    assert normalize_blocks([block])[0].normalization_version == "norm-v1"
    (result,) = normalize_blocks([block], config=NormalizationConfig(rule_version="test-v1"))
    assert block.model_dump() == before
    for field in ("block_index", "block_type", "page_number", "source_ref", "raw_text"):
        assert getattr(result, field) == before[field]
    assert result.normalization_version == "test-v1"
    assert result.metadata == {"width": 32, "visual_status": "ocr_extracted"}
    assert result.normalized_text == "AB-12"
    assert result.warnings
    assert map_norm_span_to_raw(result.span_map, 0, 5) == (2, 8)
