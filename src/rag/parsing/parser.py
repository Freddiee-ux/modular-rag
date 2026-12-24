"""Local Docling conversion for document versions and their embedded pictures."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import string
import time
import uuid
from functools import cache
from importlib.metadata import version
from io import BytesIO
from pathlib import Path

from docling.datamodel.base_models import (
    ConversionStatus,
    DocumentStream,
    InputFormat,
    VlmStopReason,
)
from docling.datamodel.pipeline_options import (
    AcceleratorOptions,
    OcrMode,
    PdfPipelineOptions,
    RapidOcrOptions,
)
from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
from docling.utils.api_image_request import api_image_request
from docling_core.types.doc import (
    DocItemLabel,
    DoclingDocument,
    GroupItem,
    GroupLabel,
    PictureItem,
    RichTableCell,
    TableItem,
    TextItem,
)
from PIL import Image
from pydantic import AnyUrl, SecretStr

from rag.core.config import VLM_CACHE_VERSION, ParsingConfig, secret_value
from rag.core.logging import clamp_third_party_loggers
from rag.parsing.schemas import (
    OCR_FAILURE_REASON,
    VLM_FAILURE_REASON,
    BlockType,
    ImageProcessingMode,
    ParsedBlock,
    ParsedDocument,
    ParseStatus,
    VisualLimitation,
    VisualStatus,
)

logger = logging.getLogger(__name__)

PARSER_NAME = "docling-slim"
VLM_EMPTY_MARKER = "[kosong]"

_BLOCK_TYPES = {
    DocItemLabel.SECTION_HEADER: BlockType.HEADING,
    DocItemLabel.TITLE: BlockType.HEADING,
    DocItemLabel.LIST_ITEM: BlockType.LIST_ITEM,
    DocItemLabel.CODE: BlockType.CODE,
    DocItemLabel.TEXT: BlockType.PARAGRAPH,
    DocItemLabel.PARAGRAPH: BlockType.PARAGRAPH,
}


@cache
def get_parser_version() -> str:
    return version(PARSER_NAME)


def _escape_txt(char: str) -> str:
    if char == "\n":
        return "\n\n"
    if char.isspace():
        return f"&#{ord(char)};"
    return "\\" + char if char in string.punctuation else char


def build_docling_converter(
    config: ParsingConfig, *, vlm_api_key: SecretStr | str | None = None
) -> DocumentConverter:
    """Build a converter for reuse across files with the same parsing settings."""
    config.validate_processing_policy(vlm_api_key=vlm_api_key)
    clamp_third_party_loggers()
    options = PdfPipelineOptions(
        artifacts_path=config.artifacts_path,
        do_ocr=config.image_mode == ImageProcessingMode.OCR,
        ocr_options=RapidOcrOptions(mode=OcrMode.FULL_PAGE, lang=config.ocr_languages),
        accelerator_options=AcceleratorOptions(num_threads=config.num_threads, device="cpu"),
        images_scale=config.images_scale,
        # VLM calls go only through _read_vlm_picture, never through Docling's own remote path.
        enable_remote_services=False,
        generate_picture_images=True,
        do_table_structure=True,
    )
    image_options = options.model_copy(
        update={"generate_picture_images": False, "do_table_structure": False}
    )
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.MD, InputFormat.IMAGE],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=image_options),
        },
    )


def _prepare_vlm_image(bitmap: Image.Image, max_dimension: int) -> Image.Image:
    image = bitmap
    if max(image.size) > max_dimension:
        ratio = max_dimension / max(image.size)
        size = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    if image.mode not in ("RGB", "RGBA", "L"):
        image = image.convert("RGB")
    return image


def _load_vlm_cache(path: Path) -> dict | None:
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cached if isinstance(cached, dict) and isinstance(cached.get("text"), str) else None


def _store_vlm_cache(path: Path, text: str, config: ParsingConfig, tokens: int | None) -> None:
    payload = {"text": text, "vlm_model": config.vlm_model, "vlm_tokens": tokens}
    tmp = path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.warning("Cannot write VLM cache entry; continuing without caching.")


def _read_vlm_picture(
    bitmap: Image.Image,
    block: ParsedBlock,
    config: ParsingConfig,
    vlm_api_key: SecretStr | str | None,
    vlm_cache_dir: Path | None,
) -> str | None:
    """Describe one picture through the VLM and return a limitation reason, or None on success."""
    if min(bitmap.size) < config.min_ocr_image_edge:
        block.visual_status = VisualStatus.SKIPPED_SIZE_LIMIT
        return "image_outside_vlm_size_bounds"

    cache_path: Path | None = None
    try:
        image = _prepare_vlm_image(bitmap, config.vlm_max_image_dimension)
        if vlm_cache_dir is not None:
            request_identity = (
                VLM_CACHE_VERSION,
                config.vlm_api_url,
                config.vlm_model,
                config.vlm_prompt,
                config.vlm_max_tokens,
            )
            digest = hashlib.sha256(json.dumps(request_identity).encode("utf-8"))
            with BytesIO() as buf:
                image.save(buf, format="PNG")
                digest.update(buf.getbuffer())
            cache_path = vlm_cache_dir / f"{digest.hexdigest()}.json"
    except Exception:
        block.visual_status = VisualStatus.VLM_FAILED
        return VLM_FAILURE_REASON

    cached = _load_vlm_cache(cache_path) if cache_path is not None else None

    if cached is not None:
        text = cached["text"].strip()
        tokens = cached.get("vlm_tokens")
        block.metadata["vlm_cached"] = True
    else:
        key = secret_value(vlm_api_key)
        headers = {"Authorization": f"Bearer {key}"} if key else None
        try:
            result = api_image_request(
                image=image,
                prompt=config.vlm_prompt,
                url=AnyUrl(config.vlm_api_url),
                timeout=config.vlm_timeout_seconds,
                headers=headers,
                model=config.vlm_model,
                max_tokens=config.vlm_max_tokens,
                temperature=0.0,
            )
        except Exception:
            result = None
        if result is None or result.error or result.stop_reason == VlmStopReason.INFERENCE_ERROR:
            block.visual_status = VisualStatus.VLM_FAILED
            return VLM_FAILURE_REASON
        text = result.text.strip()
        tokens = result.num_tokens
        if text.lower() == VLM_EMPTY_MARKER:
            text = ""
        if cache_path is not None:
            _store_vlm_cache(cache_path, text, config, tokens)

    if not text:
        block.visual_status = VisualStatus.VLM_EMPTY
        return "vlm_returned_empty_text"
    block.raw_text = text
    block.visual_status = VisualStatus.VLM_EXTRACTED
    block.metadata["vlm_model"] = config.vlm_model
    if tokens is not None:
        block.metadata["vlm_tokens"] = tokens
    return None


def _read_picture(
    item: PictureItem,
    doc: DoclingDocument,
    block: ParsedBlock,
    config: ParsingConfig,
    converter: DocumentConverter,
    vlm_api_key: SecretStr | str | None,
    vlm_cache_dir: Path | None,
) -> VisualLimitation | None:
    bitmap = item.get_image(doc)
    if bitmap is not None:
        block.metadata.update(width=bitmap.width, height=bitmap.height)

    if bitmap is None:
        block.visual_status = VisualStatus.MISSING_BITMAP
        reason = "embedded_image_bitmap_unavailable"
    elif config.image_mode == ImageProcessingMode.NONE:
        block.visual_status = VisualStatus.UNEXTRACTED_OCR_DISABLED
        reason = "image_ocr_disabled"
    elif config.image_mode == ImageProcessingMode.VLM:
        vlm_reason = _read_vlm_picture(bitmap, block, config, vlm_api_key, vlm_cache_dir)
        if vlm_reason is None:
            return None
        reason = vlm_reason
    elif (
        bitmap.width * bitmap.height > config.max_ocr_image_pixels
        or min(bitmap.size) < config.min_ocr_image_edge
    ):
        block.visual_status = VisualStatus.SKIPPED_SIZE_LIMIT
        reason = "image_outside_ocr_size_bounds"
    else:
        try:
            with BytesIO() as buf:
                bitmap.save(buf, format="PNG")
                buf.seek(0)
                result = converter.convert(
                    DocumentStream(name="picture.png", stream=buf), raises_on_error=False
                )
            if result.status != ConversionStatus.SUCCESS:
                raise ValueError("Picture conversion failed.")
            block.raw_text = "\n".join(
                t.text.strip() for t in result.document.texts if t.text.strip()
            )
        except Exception:
            block.visual_status = VisualStatus.OCR_FAILED
            reason = OCR_FAILURE_REASON
        else:
            if block.raw_text:
                block.visual_status = VisualStatus.OCR_EXTRACTED
                return None
            block.visual_status = VisualStatus.OCR_EMPTY
            reason = "ocr_returned_empty_text"

    return VisualLimitation(
        block_index=block.block_index,
        source_ref=block.source_ref,
        page_number=block.page_number,
        reason=reason,
        width=block.metadata.get("width"),
        height=block.metadata.get("height"),
    )


def _extract_blocks(
    doc: DoclingDocument,
    config: ParsingConfig,
    converter: DocumentConverter,
    *,
    is_pdf: bool,
    plain_text: str | None,
    vlm_api_key: SecretStr | str | None,
    vlm_cache_dir: Path | None,
) -> tuple[list[ParsedBlock], list[VisualLimitation]]:
    # Rich cells also appear in the body tree. Their table already includes their text.
    covered = {
        node.self_ref
        for table in doc.tables
        for cell in table.data.table_cells
        if isinstance(cell, RichTableCell)
        for node, _ in doc.iterate_items(
            root=cell.ref.resolve(doc), with_groups=True, traverse_pictures=True
        )
        if not isinstance(node, PictureItem)
    }
    blocks: list[ParsedBlock] = []
    limitations: list[VisualLimitation] = []
    for item, _ in doc.iterate_items(with_groups=True):
        if item.self_ref in covered:
            continue
        source_ref = item.self_ref
        if isinstance(item, GroupItem):
            if item.label != GroupLabel.INLINE:
                continue
            children = [ref.resolve(doc) for ref in item.children]
            runs = [child for child in children if isinstance(child, TextItem)]
            covered.update(run.self_ref for run in runs)
            text = "".join(run.text for run in runs)
            kind = BlockType.PARAGRAPH
            parent = item.parent.resolve(doc) if item.parent else None
            # A populated heading can also contain ordinary paragraphs beneath it.
            if isinstance(parent, TextItem) and not parent.text:
                kind = _BLOCK_TYPES.get(parent.label, BlockType.PARAGRAPH)
                source_ref = parent.self_ref
            provenance = [p for run in runs for p in run.prov]
        else:
            provenance = item.prov
            if isinstance(item, TextItem):
                text = item.text
                kind = _BLOCK_TYPES.get(item.label, BlockType.OTHER)
            elif isinstance(item, TableItem):
                text = item.export_to_markdown(doc=doc)
                kind = BlockType.TABLE
            elif isinstance(item, PictureItem):
                text = ""
                kind = BlockType.IMAGE
            else:
                continue

        if kind not in (BlockType.IMAGE, BlockType.TABLE) and not text.strip():
            continue
        block = ParsedBlock(
            block_index=len(blocks),
            block_type=kind,
            raw_text=text,
            source_ref=source_ref,
            page_number=min((p.page_no for p in provenance), default=None) if is_pdf else None,
        )
        if isinstance(item, PictureItem):
            limitation = _read_picture(
                item, doc, block, config, converter, vlm_api_key, vlm_cache_dir
            )
            if limitation is not None:
                limitations.append(limitation)
        blocks.append(block)
    if plain_text is not None:
        lines = ((i, line) for i, line in enumerate(plain_text.split("\n"), 1) if line.strip())
        for block, (number, line) in zip(blocks, lines, strict=True):
            if block.raw_text != line:
                raise ValueError("Docling changed literal text.")
            block.metadata["line_number"] = number
    return blocks, limitations


def parse_document(
    file_path: Path,
    *,
    config: ParsingConfig | None = None,
    version_id: uuid.UUID | None = None,
    expected_hash: str | None = None,
    converter: DocumentConverter | None = None,
    vlm_api_key: SecretStr | str | None = None,
    vlm_cache_dir: Path | None = None,
) -> ParsedDocument:
    """Parse a local file, isolating document failures from configuration errors."""
    start = time.perf_counter()
    config = config or ParsingConfig()
    config.validate_processing_policy(vlm_api_key=vlm_api_key)
    clamp_third_party_loggers()
    detected_format = file_path.suffix.lower().lstrip(".")
    blocks: list[ParsedBlock] = []
    limitations: list[VisualLimitation] = []
    error = None
    try:
        raw_bytes = file_path.read_bytes() if file_path.is_file() else None
        if raw_bytes is None:
            error = "Missing or non-regular input file."
        elif expected_hash is not None and not hmac.compare_digest(
            hashlib.sha256(raw_bytes).hexdigest(), expected_hash.strip().lower()
        ):
            error = "Document SHA-256 hash mismatch."
        else:
            name = file_path.name
            text = None
            if detected_format == "txt":
                text = raw_bytes.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
                # Mark the escaped stream as Markdown to bypass Docling's CSV detection.
                name = f"{file_path.stem}.md"
                raw_bytes = "".join(map(_escape_txt, text)).encode("utf-8")
            source = DocumentStream(name=name, stream=BytesIO(raw_bytes))
            if converter is None:
                converter = build_docling_converter(config, vlm_api_key=vlm_api_key)
            result = converter.convert(source, raises_on_error=False)
            if result.status != ConversionStatus.SUCCESS:
                error = f"Docling conversion failed ({result.status.value})."
            else:
                if detected_format != "txt":
                    detected_format = result.input.format.value
                blocks, limitations = _extract_blocks(
                    result.document,
                    config,
                    converter,
                    is_pdf=detected_format == "pdf",
                    plain_text=text,
                    vlm_api_key=vlm_api_key,
                    vlm_cache_dir=vlm_cache_dir,
                )
    except (OSError, UnicodeError):
        error = "Unable to read or decode the document."
    except Exception as exc:
        # Backend exception messages can include source paths or document content.
        error = f"Docling conversion failed ({type(exc).__name__})."

    return ParsedDocument(
        version_id=version_id,
        parser_name=PARSER_NAME,
        parser_version=get_parser_version(),
        parser_config_hash=config.config_hash(),
        detected_format=detected_format,
        status=ParseStatus.FAILED if error else ParseStatus.SUCCESS,
        duration_ms=round((time.perf_counter() - start) * 1000),
        blocks=blocks,
        visual_limitations=limitations,
        error_message=error,
    )
