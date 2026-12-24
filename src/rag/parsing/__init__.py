"""Document parsing, normalization, quality assessment, and preparation pipeline."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from rag.parsing.schemas import (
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

if TYPE_CHECKING:
    from rag.parsing.normalization import (
        map_norm_span_to_raw,
        normalize_blocks,
        normalize_text_with_spans,
    )
    from rag.parsing.parser import (
        PARSER_NAME,
        build_docling_converter,
        get_parser_version,
        parse_document,
    )
    from rag.parsing.pipeline import PreparationPipeline
    from rag.parsing.quality import assess_document_quality, revalidate_assessment
    from rag.parsing.repository import ParsingRepository

# Defer heavy parser/pipeline imports (docling/torch) so CLI startup and schema imports stay fast.
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "PARSER_NAME": ("rag.parsing.parser", "PARSER_NAME"),
    "ParsingRepository": ("rag.parsing.repository", "ParsingRepository"),
    "PreparationPipeline": ("rag.parsing.pipeline", "PreparationPipeline"),
    "assess_document_quality": ("rag.parsing.quality", "assess_document_quality"),
    "build_docling_converter": ("rag.parsing.parser", "build_docling_converter"),
    "get_parser_version": ("rag.parsing.parser", "get_parser_version"),
    "map_norm_span_to_raw": ("rag.parsing.normalization", "map_norm_span_to_raw"),
    "normalize_blocks": ("rag.parsing.normalization", "normalize_blocks"),
    "normalize_text_with_spans": ("rag.parsing.normalization", "normalize_text_with_spans"),
    "parse_document": ("rag.parsing.parser", "parse_document"),
    "revalidate_assessment": ("rag.parsing.quality", "revalidate_assessment"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "BlockType",
    "DocumentQualityAssessment",
    "ImageProcessingMode",
    "NormalizedBlock",
    "PARSER_NAME",
    "ParseStatus",
    "ParsedBlock",
    "ParsedDocument",
    "ParsingRepository",
    "PreparationItemResult",
    "PreparationPipeline",
    "PreparationReport",
    "QualityDecision",
    "QualityFinding",
    "QualitySeverity",
    "SpanMapping",
    "VisualLimitation",
    "VisualStatus",
    "assess_document_quality",
    "build_docling_converter",
    "get_parser_version",
    "map_norm_span_to_raw",
    "normalize_blocks",
    "normalize_text_with_spans",
    "parse_document",
    "revalidate_assessment",
]
