"""FR-03 checks against the installed Docling backends and synthetic documents."""

from __future__ import annotations

import json
import logging
import string
import uuid
from collections.abc import Callable
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests
from docling.datamodel.base_models import (
    ApiImageRequestResult,
    ConversionStatus,
    DocumentStream,
    InputFormat,
    VlmStopReason,
)
from docling.document_converter import DocumentConverter
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from PIL import Image, ImageDraw, ImageFont

from rag.core.config import ParsingConfig
from rag.ingestion.hashing import calculate_file_hash
from rag.parsing import parser as parser_module
from rag.parsing.parser import build_docling_converter, parse_document
from rag.parsing.schemas import BlockType, ImageProcessingMode, ParseStatus, VisualStatus

CORPUS = Path(__file__).resolve().parents[1] / "evaluation/fixtures/synthetic_corpus"
_OCR_CONFIG = ParsingConfig(image_mode=ImageProcessingMode.OCR)


@pytest.fixture(scope="module")
def converter() -> DocumentConverter:
    return build_docling_converter(_OCR_CONFIG)


def _write_pdf(path: Path) -> None:
    """Write two digital pages with a bordered table using PDF drawing commands."""
    rows = [
        ("Kode", "Parameter", "Nilai Wajib"),
        ("AB-12", "Toleransi Deviasi", "-0,05 m3/s"),
        ("GEN-99", "Batas Waktu", "14 hari kalender"),
    ]
    columns = [50, 170, 350, 530]
    grid = [f"50 {y} m 530 {y} l S" for y in range(655, 731, 25)]
    grid.extend(f"{x} 730 m {x} 655 l S" for x in columns)
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            grid.append(f"BT /F1 10 Tf {columns[j] + 8} {714 - 25 * i} Td ({cell}) Tj ET")

    pages = [
        "BT /F1 16 Tf 50 760 Td (Panduan uji digital) Tj ET\n"
        "BT /F1 10 Tf 50 735 Td (Kode Referensi: AB-12 Deviasi: -0,05 m3/s) Tj ET",
        "BT /F1 14 Tf 50 760 Td (Tabel Parameter) Tj ET\n0.8 w\n" + "\n".join(grid),
    ]
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        *(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 5 0 R >> >> /Contents {n} 0 R >>"
            for n in (6, 7)
        ),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *(f"<< /Length {len(page)} >>\nstream\n{page}\nendstream" for page in pages),
    ]
    pdf = "%PDF-1.4\n"
    offsets = ["0000000000 65535 f "]
    for n, obj in enumerate(objects, 1):
        offsets.append(f"{len(pdf):010} 00000 n ")
        pdf += f"{n} 0 obj\n{obj}\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offsets)}\n" + "\n".join(offsets)
    pdf += f"\ntrailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.write_bytes(pdf.encode("ascii"))


def test_pdf_pages_and_table(tmp_path: Path, converter: DocumentConverter) -> None:
    path = tmp_path / "parameters.pdf"
    _write_pdf(path)
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.detected_format == "pdf"
    assert {b.page_number for b in parsed.blocks} == {1, 2}
    assert any(
        "AB-12" in b.raw_text and "-0,05" in b.raw_text for b in parsed.blocks if b.page_number == 1
    )
    table = next(b for b in parsed.blocks if b.block_type == BlockType.TABLE)
    assert table.page_number == 2
    assert all(token in table.raw_text for token in ("AB-12", "-0,05", "14 hari"))


@pytest.fixture
def docx_path(tmp_path: Path) -> Path:
    doc = Document()
    doc.add_heading("Panduan", 1)
    p = doc.add_paragraph("Pengguna ")
    p.add_run("Verifikator").italic = True
    p.add_run(" memeriksa kode ")
    p.add_run("AB-12").bold = True
    p.add_run(" dengan deviasi -0,05 mÂ³/s.")
    doc.add_paragraph("   ")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Parameter"
    table.cell(0, 1).text = "Nilai"
    table.cell(1, 0).text = "Toleransi"
    cell = table.cell(1, 1)
    cell.paragraphs[0].style = "List Bullet"
    cell.paragraphs[0].text = "Nilai minimum 0,05"
    cell.add_paragraph("Satuan mÂ³/s", style="List Bullet")
    doc.add_paragraph().add_run()._r.append(
        parse_xml(
            f'<w:pict {nsdecls("w")} xmlns:v="urn:schemas-microsoft-com:vml">'
            '<v:shape style="width:200pt;height:40pt"><v:textbox><w:txbxContent>'
            "<w:p><w:r><w:t>KODE TX-88</w:t></w:r></w:p>"
            "</w:txbxContent></v:textbox></v:shape></w:pict>"
        )
    )
    doc.add_picture(_screenshot())
    doc.add_paragraph("Selesai")
    path = tmp_path / "manual.docx"
    doc.save(path)
    return path


def _screenshot() -> BytesIO:
    image = Image.new("RGB", (560, 180), "white")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((16, 16, 544, 164), radius=8, outline="black", width=2)
    for y, label in [(44, "LOGIN NIK ATAU NPWP"), (86, "SIMPAN PERUBAHAN")]:
        draw.text((280, y), label, fill="black", font=ImageFont.load_default(26), anchor="mm")
    png = BytesIO()
    image.save(png, format="PNG")
    png.seek(0)
    return png


@pytest.mark.parametrize("mode", [ImageProcessingMode.NONE, ImageProcessingMode.OCR])
def test_docx_table_picture(
    tmp_path: Path, converter: DocumentConverter, mode: ImageProcessingMode
) -> None:
    doc = Document()
    cell = doc.add_table(rows=2, cols=2).cell(1, 1)
    cell.text = "Instructions"
    cell.add_paragraph().add_run().add_picture(_screenshot())
    path = tmp_path / "cell.docx"
    doc.save(path)
    parsed = parse_document(path, config=ParsingConfig(image_mode=mode), converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    table, picture = parsed.blocks
    assert table.block_type == BlockType.TABLE and "Instructions" in table.raw_text
    assert picture.block_type == BlockType.IMAGE
    if mode == ImageProcessingMode.OCR:
        assert picture.visual_status == VisualStatus.OCR_EXTRACTED
        assert "SIMPAN PERUBAHAN" in picture.raw_text.upper()
        assert not parsed.visual_limitations
    else:
        assert picture.visual_status == VisualStatus.UNEXTRACTED_OCR_DISABLED
        (gap,) = parsed.visual_limitations
        assert gap.source_ref == picture.source_ref
        assert gap.reason == "image_ocr_disabled"


@pytest.mark.parametrize("failure", ["save", "convert", "status"])
def test_picture_failure_preserves_document(
    docx_path: Path, converter: DocumentConverter, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    document = converter.convert(docx_path)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic picture failure")

    def convert(source: DocumentStream, **kwargs):
        if source.name == docx_path.name:
            return document
        if failure == "convert":
            fail()
        return SimpleNamespace(status=ConversionStatus.FAILURE)

    if failure == "save":
        monkeypatch.setattr(Image.Image, "save", fail)
    monkeypatch.setattr(converter, "convert", convert)
    parsed = parse_document(docx_path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.blocks[0].raw_text == "Panduan"
    assert parsed.blocks[-1].raw_text == "Selesai"
    (gap,) = parsed.visual_limitations
    assert gap.reason == "ocr_conversion_failed"
    assert parsed.blocks[gap.block_index].visual_status == VisualStatus.OCR_FAILED


@pytest.mark.parametrize("suffix", [".md", ".docx"])
def test_formatted_heading_and_list(
    tmp_path: Path, converter: DocumentConverter, suffix: str
) -> None:
    path = tmp_path / f"formatted{suffix}"
    if suffix == ".md":
        path.write_text("# Heading **bold**\n\n- Item **AB-12**\n", encoding="utf-8")
    else:
        doc = Document()
        doc.add_heading("Heading ", 1).add_run("bold").bold = True
        doc.add_paragraph("Item ", style="List Bullet").add_run("AB-12").bold = True
        doc.save(path)
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert [(b.block_type, b.raw_text) for b in parsed.blocks] == [
        (BlockType.HEADING, "Heading bold"),
        (BlockType.LIST_ITEM, "Item AB-12"),
    ]
    assert all(b.source_ref.startswith("#/texts/") for b in parsed.blocks)


def test_docx_structure_and_screenshot(docx_path: Path, converter: DocumentConverter) -> None:
    parsed = parse_document(docx_path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.detected_format == "docx"
    assert not parsed.visual_limitations
    blocks = parsed.blocks
    assert all(b.block_index == i and b.page_number is None for i, b in enumerate(blocks))
    assert all(b.raw_text.strip() for b in blocks)
    assert any(
        b.block_type == BlockType.PARAGRAPH
        and b.raw_text == "Pengguna Verifikator memeriksa kode AB-12 dengan deviasi -0,05 mÂ³/s."
        for b in blocks
    )
    for bullet in ("Nilai minimum 0,05", "Satuan mÂ³/s"):
        assert [b.block_type for b in blocks if bullet in b.raw_text] == [BlockType.TABLE]
    assert any("KODE TX-88" in b.raw_text for b in blocks)
    image = next(b for b in blocks if b.block_type == BlockType.IMAGE)
    assert image.visual_status == VisualStatus.OCR_EXTRACTED
    assert "SIMPAN PERUBAHAN" in image.raw_text.upper()
    assert blocks[image.block_index + 1].raw_text == "Selesai"


@pytest.mark.parametrize(
    ("config", "status", "reason"),
    [
        (
            ParsingConfig(image_mode=ImageProcessingMode.NONE),
            VisualStatus.UNEXTRACTED_OCR_DISABLED,
            "image_ocr_disabled",
        ),
        (
            ParsingConfig(image_mode=ImageProcessingMode.OCR, max_ocr_image_pixels=10_000),
            VisualStatus.SKIPPED_SIZE_LIMIT,
            "image_outside_ocr_size_bounds",
        ),
        (
            ParsingConfig(image_mode=ImageProcessingMode.OCR, min_ocr_image_edge=181),
            VisualStatus.SKIPPED_SIZE_LIMIT,
            "image_outside_ocr_size_bounds",
        ),
    ],
)
def test_docx_visual_limitations(
    docx_path: Path,
    converter: DocumentConverter,
    config: ParsingConfig,
    status: VisualStatus,
    reason: str,
) -> None:
    parsed = parse_document(docx_path, config=config, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    (gap,) = parsed.visual_limitations
    image = parsed.blocks[gap.block_index]
    assert image.block_type == BlockType.IMAGE
    assert image.source_ref == gap.source_ref
    assert image.visual_status == status
    assert image.raw_text == ""
    assert gap.reason == reason
    assert gap.page_number is None
    assert (gap.width, gap.height) == (560, 180)
    assert image.metadata == {"width": 560, "height": 180}


def test_docx_ocr_empty(tmp_path: Path, converter: DocumentConverter) -> None:
    doc = Document()
    doc.add_paragraph("Empty frame")
    image = Image.new("RGB", (560, 180), "white")
    ImageDraw.Draw(image).rectangle((10, 10, 550, 165), outline="black", width=3)
    png = BytesIO()
    image.save(png, format="PNG")
    doc.add_picture(png)
    path = tmp_path / "frame.docx"
    doc.save(path)
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    (gap,) = parsed.visual_limitations
    assert gap.reason == "ocr_returned_empty_text"
    assert (gap.width, gap.height) == (560, 180)
    assert parsed.blocks[gap.block_index].visual_status == VisualStatus.OCR_EMPTY


def test_markdown(converter: DocumentConverter) -> None:
    path = CORPUS / "joss_synthetic/tickets/TK-2026-002.md"
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.detected_format == "md"
    assert all(b.page_number is None for b in parsed.blocks)
    text = "\n".join(b.raw_text for b in parsed.blocks)
    assert all(value in text for value in ("AB-12", "-0,05 m3/s", "PENDING"))
    assert "<b>" not in text and "</b>" not in text
    assert parsed.blocks[0].block_type == BlockType.HEADING
    assert any(b.block_type == BlockType.LIST_ITEM for b in parsed.blocks)


def test_markdown_missing_bitmap(tmp_path: Path, converter: DocumentConverter) -> None:
    path = tmp_path / "image.md"
    path.write_text("![button](missing.png)", encoding="utf-8")
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    (gap,) = parsed.visual_limitations
    assert gap.reason == "embedded_image_bitmap_unavailable"
    assert parsed.blocks[gap.block_index].visual_status == VisualStatus.MISSING_BITMAP


def test_txt_provenance(converter: DocumentConverter) -> None:
    path = CORPUS / "generic_synthetic/panduan_operasional.txt"
    version_id = uuid.uuid4()
    parsed = parse_document(
        path,
        config=_OCR_CONFIG,
        converter=converter,
        version_id=version_id,
        expected_hash=calculate_file_hash(path),
    )
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.version_id == version_id
    assert parsed.parser_config_hash == _OCR_CONFIG.config_hash()
    assert parsed.parser_name == "docling-slim"
    assert parsed.parser_version == version("docling-slim")
    assert parsed.detected_format == "txt"
    assert all(b.page_number is None for b in parsed.blocks)
    assert [b.metadata["line_number"] for b in parsed.blocks] == [1, 2, 4, 5, 7, 8]
    text = "\n".join(b.raw_text for b in parsed.blocks)
    assert all(value in text for value in ("GEN-OPS-99", "17:00 WIB", "SHA-256"))


def test_literal_txt(tmp_path: Path, converter: DocumentConverter) -> None:
    lines = [
        "# keep hash",
        "*keep asterisks*",
        "_underscore_",
        "nama_variabel_satu",
        "-0,05 mÂ³/s",
        "AB-12",
        "[bracket]",
        "a < b > c",
        "<b>text</b>",
        "~~keep~~",
        "- bullet",
        "+ plus",
        "1. numbered",
        "`code`",
        r"C:\tmp\path",
        "    indent\t  ",
        "![button](missing.png)",
        "&amp;",
        string.punctuation,
    ]
    path = tmp_path / "literal.txt"
    path.write_bytes("\r\n".join(lines).encode("utf-8-sig"))
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert [b.raw_text for b in parsed.blocks] == lines
    assert all(b.block_type == BlockType.PARAGRAPH for b in parsed.blocks)


@pytest.mark.parametrize(
    "text",
    [
        "Hello world\nSecond line\n",
        "Code: AB-12\nLimit: 14\n",
        "a,b,c\n1,2,3\n",
        "\u00a0one\u00a0\n\u2003two\u2003\n\u3000three\u3000\n",
    ],
)
def test_txt_exact_lines(tmp_path: Path, converter: DocumentConverter, text: str) -> None:
    path = tmp_path / "lines.txt"
    path.write_bytes(text.encode())
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.detected_format == "txt"
    assert [b.raw_text for b in parsed.blocks] == text.splitlines()


@pytest.mark.parametrize("suffix", [".md", ".txt"])
def test_debug_logging_excludes_document_text(
    tmp_path: Path, converter: DocumentConverter, caplog: pytest.LogCaptureFixture, suffix: str
) -> None:
    marker = "CANARY-SECRET-DO-NOT-LOG-991"
    path = tmp_path / f"private{suffix}"
    path.write_text(marker, encoding="utf-8")
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="docling")
    parsed = parse_document(path, config=_OCR_CONFIG, converter=converter)
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.blocks[0].raw_text == marker
    assert marker not in caplog.text
    assert all(marker not in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("suffix", [".md", ".txt"])
def test_conversion_uses_verified_bytes(
    tmp_path: Path, converter: DocumentConverter, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    path = tmp_path / f"original{suffix}"
    path.write_bytes(b"Original text")
    expected = calculate_file_hash(path)
    convert = converter.convert

    def replace_then_convert(source: DocumentStream, **kwargs):
        path.write_bytes(b"Changed text")
        return convert(source, **kwargs)

    monkeypatch.setattr(converter, "convert", replace_then_convert)
    parsed = parse_document(
        path, config=_OCR_CONFIG, converter=converter, expected_hash=f" {expected.upper()} "
    )
    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert [b.raw_text for b in parsed.blocks] == ["Original text"]


def test_converter_uses_local_artifacts(tmp_path: Path) -> None:
    converter = build_docling_converter(
        ParsingConfig(image_mode=ImageProcessingMode.OCR, artifacts_path=tmp_path)
    )
    for fmt in (InputFormat.PDF, InputFormat.IMAGE):
        assert converter.format_to_options[fmt].pipeline_options.artifacts_path == tmp_path


@pytest.mark.parametrize(
    ("name", "data", "expected_hash"),
    [
        ("corrupt.pdf", b"invalid PDF", None),
        ("corrupt.docx", b"invalid ZIP", None),
        ("missing.txt", None, None),
        (".", None, None),
        ("bad.txt", b"\xff", None),
        ("changed.txt", b"changed", "0" * 64),
    ],
)
def test_failed_parse(
    tmp_path: Path,
    converter: DocumentConverter,
    name: str,
    data: bytes | None,
    expected_hash: str | None,
) -> None:
    path = tmp_path / name
    if data is not None:
        path.write_bytes(data)
    parsed = parse_document(
        path, config=_OCR_CONFIG, converter=converter, expected_hash=expected_hash
    )
    assert parsed.status == ParseStatus.FAILED
    assert parsed.blocks == []
    assert parsed.error_message and path.name not in parsed.error_message
    assert parsed.duration_ms >= 0


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (ParsingConfig(), "VLM"),
        (
            ParsingConfig(image_mode=ImageProcessingMode.OCR, enable_remote_services=True),
            "only permitted when image_mode='vlm'",
        ),
    ],
)
def test_reject_unapproved_processing(
    config: ParsingConfig, message: str, converter: DocumentConverter
) -> None:
    with pytest.raises(ValueError, match=message):
        build_docling_converter(config)
    with pytest.raises(ValueError, match=message):
        parse_document(
            CORPUS / "generic_synthetic/panduan_operasional.txt", config=config, converter=converter
        )


VLM_KEY = "vlm-canary-key-7731"


def _vlm_config(**overrides: Any) -> ParsingConfig:
    return ParsingConfig(enable_remote_services=True, **overrides)


def _png_stream(size: tuple[int, int], color: str = "white") -> BytesIO:
    # Docling drops uniformly colored pictures from the body tree, so draw some content.
    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 2, size[0] // 2, size[1] // 2), outline="black", fill="gray")
    draw.line((0, 0, size[0], size[1]), fill="black", width=2)
    png = BytesIO()
    image.save(png, format="PNG")
    png.seek(0)
    return png


def _picture_docx(
    path: Path, sizes: list[tuple[int, int]], *, first_in_table_cell: bool = False
) -> Path:
    doc = Document()
    doc.add_paragraph("Teks sebelum gambar")
    for index, size in enumerate(sizes):
        stream = _png_stream(size, ("white", "red", "blue", "green")[index % 4])
        if index == 0 and first_in_table_cell:
            cell = doc.add_table(rows=2, cols=2).cell(1, 1)
            cell.text = "Instructions"
            cell.add_paragraph().add_run().add_picture(stream)
        else:
            doc.add_picture(stream)
    doc.add_paragraph("Teks setelah gambar")
    doc.save(path)
    return path


def _vlm_result(
    text: str = "Tombol SIMPAN PERUBAHAN",
    *,
    tokens: int | None = 42,
    error: str | None = None,
    stop: VlmStopReason = VlmStopReason.END_OF_SEQUENCE,
) -> ApiImageRequestResult:
    return ApiImageRequestResult(text=text, num_tokens=tokens, stop_reason=stop, error=error)


class _FakeVlm:
    def __init__(self, *responses: ApiImageRequestResult | Exception) -> None:
        self.responses = list(responses) or [_vlm_result()]
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> ApiImageRequestResult:
        self.calls.append(kwargs)
        response = self.responses[min(len(self.calls), len(self.responses)) - 1]
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def fake_vlm(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeVlm]:
    def install(*responses: ApiImageRequestResult | Exception) -> _FakeVlm:
        fake = _FakeVlm(*responses)
        monkeypatch.setattr(parser_module, "api_image_request", fake)
        return fake

    return install


@pytest.fixture(scope="module")
def vlm_converter() -> DocumentConverter:
    return build_docling_converter(_vlm_config(), vlm_api_key=VLM_KEY)


def _parse_vlm(path: Path, converter: DocumentConverter, **kwargs: Any) -> Any:
    config = kwargs.pop("config", _vlm_config())
    return parse_document(
        path, config=config, converter=converter, vlm_api_key=kwargs.pop("key", VLM_KEY), **kwargs
    )


def test_vlm_reads_cell_and_body_pictures(
    tmp_path: Path, vlm_converter: DocumentConverter, fake_vlm: Callable[..., _FakeVlm]
) -> None:
    fake = fake_vlm(_vlm_result("Menu LOGIN", tokens=11), _vlm_result("Tombol SIMPAN", tokens=None))
    path = _picture_docx(tmp_path / "gui.docx", [(300, 120), (320, 140)], first_in_table_cell=True)
    config = _vlm_config(vlm_model="google/gemma-test", vlm_max_tokens=512, vlm_timeout_seconds=9)

    parsed = _parse_vlm(path, vlm_converter, config=config)

    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    pictures = [b for b in parsed.blocks if b.block_type == BlockType.IMAGE]
    assert [b.visual_status for b in pictures] == [VisualStatus.VLM_EXTRACTED] * 2
    assert [b.raw_text for b in pictures] == ["Menu LOGIN", "Tombol SIMPAN"]
    assert pictures[0].metadata["vlm_model"] == "google/gemma-test"
    assert pictures[0].metadata["vlm_tokens"] == 11
    assert "vlm_tokens" not in pictures[1].metadata
    assert not parsed.visual_limitations
    assert any(
        b.block_type == BlockType.TABLE and "Instructions" in b.raw_text for b in parsed.blocks
    )
    assert parsed.blocks[0].raw_text == "Teks sebelum gambar"
    assert parsed.blocks[-1].raw_text == "Teks setelah gambar"
    call = fake.calls[0]
    assert str(call["url"]) == config.vlm_api_url
    assert call["headers"] == {"Authorization": f"Bearer {VLM_KEY}"}
    assert call["prompt"] == config.vlm_prompt
    assert (call["model"], call["max_tokens"], call["temperature"], call["timeout"]) == (
        "google/gemma-test",
        512,
        0.0,
        9,
    )
    assert VLM_KEY not in parsed.model_dump_json()
    assert parsed.parser_config_hash == config.config_hash()


def test_vlm_downscales_large_pictures_and_skips_icons(
    tmp_path: Path, vlm_converter: DocumentConverter, fake_vlm: Callable[..., _FakeVlm]
) -> None:
    fake = fake_vlm()
    path = _picture_docx(tmp_path / "sizes.docx", [(3200, 1000), (16, 16)])

    parsed = _parse_vlm(path, vlm_converter)

    big, icon = [b for b in parsed.blocks if b.block_type == BlockType.IMAGE]
    assert len(fake.calls) == 1
    assert fake.calls[0]["image"].size == (1600, 500)
    assert (big.metadata["width"], big.metadata["height"]) == (3200, 1000)
    assert big.visual_status == VisualStatus.VLM_EXTRACTED
    assert icon.visual_status == VisualStatus.SKIPPED_SIZE_LIMIT
    (gap,) = parsed.visual_limitations
    assert gap.reason == "image_outside_vlm_size_bounds"
    assert gap.block_index == icon.block_index


@pytest.mark.parametrize("marker", ["[KOSONG]", "  [kosong]\n", ""])
def test_vlm_empty_answer_is_recorded_and_cached(
    tmp_path: Path,
    vlm_converter: DocumentConverter,
    fake_vlm: Callable[..., _FakeVlm],
    marker: str,
) -> None:
    fake = fake_vlm(_vlm_result(marker))
    path = _picture_docx(tmp_path / "cover.docx", [(300, 120)])
    cache = tmp_path / "cache"

    first = _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)
    second = _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)

    for parsed in (first, second):
        (picture,) = [b for b in parsed.blocks if b.block_type == BlockType.IMAGE]
        assert picture.visual_status == VisualStatus.VLM_EMPTY
        assert picture.raw_text == ""
        (gap,) = parsed.visual_limitations
        assert gap.reason == "vlm_returned_empty_text"
    assert len(fake.calls) == 1
    assert second.blocks[1].metadata["vlm_cached"] is True


@pytest.mark.parametrize(
    "failure",
    [
        _vlm_result("", tokens=0, error="boom", stop=VlmStopReason.INFERENCE_ERROR),
        _vlm_result("partial", error="refused"),
        _vlm_result("partial", stop=VlmStopReason.INFERENCE_ERROR),
        RuntimeError(f"transport failure {VLM_KEY}"),
    ],
)
def test_vlm_failure_is_isolated_and_not_cached(
    tmp_path: Path,
    vlm_converter: DocumentConverter,
    fake_vlm: Callable[..., _FakeVlm],
    failure: ApiImageRequestResult | Exception,
) -> None:
    fake = fake_vlm(failure)
    path = _picture_docx(tmp_path / "fail.docx", [(300, 120)])
    cache = tmp_path / "cache"

    parsed = _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)

    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert parsed.blocks[0].raw_text == "Teks sebelum gambar"
    assert parsed.blocks[-1].raw_text == "Teks setelah gambar"
    (picture,) = [b for b in parsed.blocks if b.block_type == BlockType.IMAGE]
    assert picture.visual_status == VisualStatus.VLM_FAILED
    assert picture.raw_text == ""
    (gap,) = parsed.visual_limitations
    assert gap.reason == "vlm_request_failed"
    assert not cache.exists() or not list(cache.iterdir())
    assert VLM_KEY not in parsed.model_dump_json()
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "override",
    [
        {"vlm_prompt": "Prompt lain."},
        {"vlm_model": "other/model"},
        {"vlm_api_url": "https://other.example/v1/chat/completions"},
        {"vlm_max_tokens": 2048},
    ],
)
def test_vlm_cache_only_reuses_matching_requests(
    tmp_path: Path,
    vlm_converter: DocumentConverter,
    fake_vlm: Callable[..., _FakeVlm],
    override: dict[str, Any],
) -> None:
    fake = fake_vlm(_vlm_result("Diagram A", tokens=5), _vlm_result("Diagram B", tokens=6))
    path = _picture_docx(tmp_path / "cached.docx", [(300, 120)])
    cache = tmp_path / "cache" / "dataset" / "version"

    first = _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)
    second = _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)

    assert len(fake.calls) == 1
    picture_1, picture_2 = (
        next(b for b in doc.blocks if b.block_type == BlockType.IMAGE) for doc in (first, second)
    )
    assert picture_1.raw_text == picture_2.raw_text == "Diagram A"
    assert "vlm_cached" not in picture_1.metadata
    assert picture_2.metadata == {**picture_1.metadata, "vlm_cached": True}
    (entry,) = cache.glob("*.json")
    assert not list(cache.glob("*.tmp"))
    assert json.loads(entry.read_text(encoding="utf-8")) == {
        "text": "Diagram A",
        "vlm_model": "google/gemma-4-31b-it",
        "vlm_tokens": 5,
    }
    assert VLM_KEY not in entry.read_text(encoding="utf-8")

    changed = _parse_vlm(path, vlm_converter, config=_vlm_config(**override), vlm_cache_dir=cache)
    assert len(fake.calls) == 2
    assert (
        next(b for b in changed.blocks if b.block_type == BlockType.IMAGE).raw_text == "Diagram B"
    )
    assert len(list(cache.glob("*.json"))) == 2

    entry.write_text("not json", encoding="utf-8")
    _parse_vlm(path, vlm_converter, vlm_cache_dir=cache)
    assert len(fake.calls) == 3


def test_vlm_without_cache_dir_writes_nothing(
    tmp_path: Path,
    vlm_converter: DocumentConverter,
    fake_vlm: Callable[..., _FakeVlm],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = fake_vlm()
    path = _picture_docx(tmp_path / "nocache.docx", [(300, 120)])
    monkeypatch.chdir(tmp_path)

    _parse_vlm(path, vlm_converter)
    _parse_vlm(path, vlm_converter)

    assert len(fake.calls) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nocache.docx"]


def test_vlm_policy_is_enforced_before_any_request(
    tmp_path: Path, fake_vlm: Callable[..., _FakeVlm]
) -> None:
    fake = fake_vlm()
    path = _picture_docx(tmp_path / "policy.docx", [(300, 120)])

    for config, key, message in (
        (ParsingConfig(image_mode=ImageProcessingMode.VLM), VLM_KEY, "enable_remote_services"),
        (_vlm_config(), None, "VLM_API_KEY"),
    ):
        with pytest.raises(ValueError, match=message):
            build_docling_converter(config, vlm_api_key=key)
        with pytest.raises(ValueError, match=message):
            parse_document(path, config=config, vlm_api_key=key)
    assert not fake.calls


def test_vlm_loopback_endpoint_needs_no_key_or_remote_flag(
    tmp_path: Path, fake_vlm: Callable[..., _FakeVlm]
) -> None:
    fake = fake_vlm()
    path = _picture_docx(tmp_path / "local.docx", [(300, 120)])
    config = ParsingConfig(
        image_mode=ImageProcessingMode.VLM, vlm_api_url="http://localhost:11434/v1/chat/completions"
    )

    parsed = parse_document(path, config=config)

    assert parsed.status == ParseStatus.SUCCESS, parsed.error_message
    assert fake.calls[0]["headers"] is None
    assert fake.calls[0]["url"].host == "localhost"


def test_vlm_mode_disables_pdf_ocr_and_keeps_docling_remote_services_off() -> None:
    converter = build_docling_converter(_vlm_config(), vlm_api_key=VLM_KEY)
    options = converter.format_to_options[InputFormat.PDF].pipeline_options
    assert not options.do_ocr
    assert not options.enable_remote_services
    assert options.generate_picture_images
    ocr = build_docling_converter(_OCR_CONFIG).format_to_options[InputFormat.PDF]
    assert ocr.pipeline_options.do_ocr


class _FakeResponse:
    def __init__(self, status: int, body: str) -> None:
        self.status_code, self.text, self.ok = status, body, status < 400
        self.headers = {"content-type": "application/json"}


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (500, "SERVER-BODY-CANARY echo of Bearer {key}", VisualStatus.VLM_FAILED),
        (200, "SERVER-BODY-CANARY not json {key}", VisualStatus.VLM_FAILED),
        (
            200,
            json.dumps(
                {
                    "id": "chatcmpl-1",
                    "created": 1,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Layar LOGIN"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 6, "total_tokens": 21},
                }
            ),
            VisualStatus.VLM_EXTRACTED,
        ),
    ],
)
def test_vlm_http_layer_never_logs_keys_or_response_bodies(
    tmp_path: Path,
    vlm_converter: DocumentConverter,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
    body: str,
    expected: VisualStatus,
) -> None:
    sent: list[dict[str, Any]] = []

    def post(self: requests.Session, url: str, **kwargs: Any) -> _FakeResponse:
        sent.append({"url": url, **kwargs})
        return _FakeResponse(status, body.replace("{key}", VLM_KEY))

    monkeypatch.setattr(requests.Session, "post", post)
    path = _picture_docx(tmp_path / "http.docx", [(300, 120)])
    for name in (None, "docling", "requests", "urllib3", "docling.utils.api_image_request"):
        caplog.set_level(logging.DEBUG, logger=name)

    parsed = _parse_vlm(path, vlm_converter)

    (picture,) = [b for b in parsed.blocks if b.block_type == BlockType.IMAGE]
    assert picture.visual_status == expected
    assert len(sent) == 1
    assert sent[0]["headers"]["Authorization"] == f"Bearer {VLM_KEY}"
    assert sent[0]["json"]["model"] == "google/gemma-4-31b-it"
    assert sent[0]["json"]["messages"][0]["content"][0]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    assert "SERVER-BODY-CANARY" not in caplog.text
    assert VLM_KEY not in caplog.text
    assert "base64" not in caplog.text
    assert VLM_KEY not in parsed.model_dump_json()
