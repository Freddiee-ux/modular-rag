"""Reproducible aggregate profiler for the local JOSS pilot dataset.

Privacy guarantee:
- Emits aggregate statistics only.
- Never writes or prints raw document text, filenames, directory names,
  relative paths, metadata values, or private identifiers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from rag.core.config import get_project_root, load_dataset_config

CHUNK_SIZE = 65536

# Generic structural regexes (aggregate counts only; matched text is never emitted)
_RE_H1 = re.compile(r"^#\s+\S", re.MULTILINE)
_RE_H2 = re.compile(r"^##\s+\S", re.MULTILINE)
_RE_H3 = re.compile(r"^###+\s+\S", re.MULTILINE)
_RE_HR = re.compile(r"^\s*(?:---+|___+|\*\*\*+)\s*$", re.MULTILINE)
_RE_BOLD_KV = re.compile(
    r"^(?:[-*]\s+)?\*\*[^*\n]{1,50}:?\*\*\s*:?\s*\S",
    re.MULTILINE,
)
_RE_BULLET_KV = re.compile(r"^[-*]\s+[A-Za-z][A-Za-z0-9 _/-]{1,35}:\s+\S", re.MULTILINE)
_RE_PLAIN_KV = re.compile(r"^[A-Za-z][A-Za-z0-9 _/-]{1,35}:\s+\S", re.MULTILINE)
_RE_BLOCKQUOTE = re.compile(r"^>\s*\S", re.MULTILINE)
_RE_TABLE_SEP = re.compile(r"^\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?$", re.MULTILINE)
_RE_CODE_FENCE = re.compile(r"^```", re.MULTILINE)
_RE_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_RE_MD_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
_RE_HTML_TAG = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*)?>")
_RE_ISO_DATE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
_RE_ISO_TIMESTAMP = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?\b")
_RE_SLASH_DATE = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-](?:19|20)?\d{2}\b")
_RE_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_RE_DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
_RE_TICKET_CODE = re.compile(r"\b[A-Z]{2,10}-\d{2,10}\b|(?<!\w)#\d{3,10}\b")
_RE_NUMBER_TOKEN = re.compile(
    r"(?<!\w)(?:Rp\.?\s*)?\d+(?:[.,]\d+)*(?:\s*(?:%|ms|s|kb|mb|gb|hari|jam|menit|detik|usd|idr))?(?!\w)",
    re.IGNORECASE,
)
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# Stricter phone pattern to avoid matching ISO dates or generic numeric IDs
_RE_PHONE = re.compile(r"(?<!\w)(?:\+62|62|08)\d{1,3}[\s-]?\d{3,4}[\s-]?\d{3,5}(?!\w)")
_RE_URL = re.compile(r"https?://\S+")
_RE_WORD = re.compile(r"[A-Za-zÀ-ÿ0-9]+")

# Lightweight stopword sets for rough aggregate language signal
_ID_STOPWORDS = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "untuk",
        "dengan",
        "pada",
        "adalah",
        "tidak",
        "ini",
        "itu",
        "atau",
        "dapat",
        "akan",
        "juga",
        "sudah",
        "belum",
        "mohon",
        "terima",
        "kasih",
        "bisa",
        "silakan",
        "kami",
        "anda",
    }
)
_EN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "have",
        "not",
        "are",
        "was",
        "you",
        "your",
        "please",
        "can",
        "will",
        "should",
        "error",
        "issue",
        "file",
        "data",
        "user",
        "system",
    }
)

_OOXML_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "dc": "http://purl.org/dc/elements/1.1/",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dcterms": "http://purl.org/dc/terms/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
}


def _percentile(sorted_vals: list[int | float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return float(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f))


def summarize_numeric(values: list[int | float]) -> dict[str, Any]:
    """Compute aggregate distribution statistics."""
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "total": sum(ordered),
        "min": ordered[0],
        "p10": round(_percentile(ordered, 0.10) or 0.0, 2),
        "p25": round(_percentile(ordered, 0.25) or 0.0, 2),
        "median": round(float(statistics.median(ordered)), 2),
        "mean": round(float(statistics.mean(ordered)), 2),
        "p75": round(_percentile(ordered, 0.75) or 0.0, 2),
        "p90": round(_percentile(ordered, 0.90) or 0.0, 2),
        "p95": round(_percentile(ordered, 0.95) or 0.0, 2),
        "max": ordered[-1],
    }


def size_bucket(num_bytes: int) -> str:
    if num_bytes == 0:
        return "0_bytes"
    if num_bytes < 1024:
        return "1B_to_1KB"
    if num_bytes < 10 * 1024:
        return "1KB_to_10KB"
    if num_bytes < 100 * 1024:
        return "10KB_to_100KB"
    if num_bytes < 1024 * 1024:
        return "100KB_to_1MB"
    if num_bytes < 10 * 1024 * 1024:
        return "1MB_to_10MB"
    return "gt_10MB"


def sha256_streaming(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def check_os_hidden_flags(stat_res: os.stat_result, file_name: str) -> tuple[bool, bool, bool]:
    """Return (is_dotfile, is_os_hidden_attr, is_os_system_attr)."""
    is_dotfile = file_name.startswith(".")
    attrs = getattr(stat_res, "st_file_attributes", 0)
    hidden_flag = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)
    system_flag = getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 0x4)
    return (is_dotfile, bool(attrs & hidden_flag), bool(attrs & system_flag))


def detect_language_signal(text: str) -> str:
    tokens = [tok.lower() for tok in _RE_WORD.findall(text)]
    if len(tokens) < 20:
        return "too_short"
    id_hits = sum(1 for tok in tokens if tok in _ID_STOPWORDS)
    en_hits = sum(1 for tok in tokens if tok in _EN_STOPWORDS)
    if id_hits == 0 and en_hits == 0:
        return "undetermined"
    if id_hits >= en_hits * 1.5 and id_hits >= 3:
        return "indonesian_dominant"
    if en_hits >= id_hits * 1.5 and en_hits >= 3:
        return "english_dominant"
    return "mixed_id_en"


def extract_markdown_features(
    path: Path,
    source_id: str,
    known_posix_set: set[str],
) -> dict[str, Any]:
    raw_bytes = path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    has_null_bytes = b"\x00" in raw_bytes
    utf8_valid = True
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        utf8_valid = False
        text = raw_bytes.decode("utf-8", errors="replace")

    crlf_count = text.count("\r\n")
    lf_only_count = text.count("\n") - crlf_count
    if crlf_count > 0 and lf_only_count > 0:
        line_ending = "mixed"
    elif crlf_count > 0:
        line_ending = "crlf"
    elif lf_only_count > 0:
        line_ending = "lf"
    else:
        line_ending = "none"

    norm_text = text.replace("\r\n", "\n")
    stripped = norm_text.strip()
    lines = norm_text.splitlines()
    non_empty_lines = [line for line in lines if line.strip()]
    words = _RE_WORD.findall(norm_text)

    has_yaml_frontmatter = (
        len(lines) >= 3
        and lines[0].strip() == "---"
        and any(line.strip() == "---" for line in lines[1:40])
    )
    top_slice = "\n".join(lines[:35])
    bold_kv_top = len(_RE_BOLD_KV.findall(top_slice))
    bullet_kv_top = len(_RE_BULLET_KV.findall(top_slice))
    plain_kv_top = len(_RE_PLAIN_KV.findall(top_slice))

    h1_count = len(_RE_H1.findall(norm_text))
    h2_count = len(_RE_H2.findall(norm_text))
    h3_count = len(_RE_H3.findall(norm_text))
    hr_count = len(_RE_HR.findall(norm_text))
    blockquote_count = len(_RE_BLOCKQUOTE.findall(norm_text))
    table_count = len(_RE_TABLE_SEP.findall(norm_text))
    code_fence_markers = len(_RE_CODE_FENCE.findall(norm_text))
    image_ref_count = len(_RE_MD_IMAGE.findall(norm_text))
    links = _RE_MD_LINK.findall(norm_text)

    parent_posix = Path(source_id).parent.as_posix()
    internal_md_targets: list[str] = []
    resolved_internal_md_targets: list[str] = []
    for target in links:
        clean_target = target.strip().split("#", 1)[0].split("?", 1)[0]
        if clean_target.lower().endswith(".md") and not clean_target.startswith(
            ("http://", "https://")
        ):
            internal_md_targets.append(clean_target)
            if parent_posix and parent_posix != ".":
                joined = os.path.normpath(f"{parent_posix}/{clean_target}").replace("\\", "/")
            else:
                joined = os.path.normpath(clean_target).replace("\\", "/")
            if joined in known_posix_set:
                resolved_internal_md_targets.append(joined)

    lines_with_internal_md_link = sum(
        1 for line in non_empty_lines if ".md)" in line.lower() or ".md#" in line.lower()
    )

    # Structural ticket-code / stem pattern detection (hash only, never raw value)
    ticket_matches = _RE_TICKET_CODE.findall(top_slice)
    stem = path.stem
    stem_lower = stem.lower()
    is_index_named = (
        stem_lower in {"index", "readme", "daftar", "toc"}
        or stem_lower.startswith("index")
        or stem_lower.endswith("_index")
        or stem_lower.endswith("-index")
    )
    is_index_structural = is_index_named or (
        len(internal_md_targets) >= 4
        and len(internal_md_targets) / max(len(non_empty_lines), 1) >= 0.2
    )

    # Compute anonymized hash of first detected ticket code (if any) for uniqueness count only
    primary_code_hash: str | None = None
    if ticket_matches:
        primary_code_hash = hashlib.sha256(ticket_matches[0].encode("utf-8")).hexdigest()[:16]
    else:
        stem_code = _RE_TICKET_CODE.findall(stem)
        if stem_code:
            primary_code_hash = hashlib.sha256(stem_code[0].encode("utf-8")).hexdigest()[:16]
        elif re.search(r"\d{3,}", stem):
            digits = re.findall(r"\d{3,}", stem)[0]
            primary_code_hash = hashlib.sha256(f"stem:{digits}".encode()).hexdigest()[:16]

    iso_timestamps = _RE_ISO_TIMESTAMP.findall(norm_text)
    iso_dates = _RE_ISO_DATE.findall(norm_text)
    norm_content_hash = hashlib.sha256(re.sub(r"\s+", " ", stripped).encode("utf-8")).hexdigest()

    return {
        "utf8_valid": utf8_valid,
        "has_bom": has_bom,
        "has_null_bytes": has_null_bytes,
        "has_replacement_char": "\ufffd" in text,
        "line_ending": line_ending,
        "is_whitespace_only": len(stripped) == 0,
        "char_count": len(norm_text),
        "word_count": len(words),
        "line_count": len(lines),
        "non_empty_line_count": len(non_empty_lines),
        "has_yaml_frontmatter": has_yaml_frontmatter,
        "bold_kv_top_count": bold_kv_top,
        "bullet_kv_top_count": bullet_kv_top,
        "plain_kv_top_count": plain_kv_top,
        "h1_count": h1_count,
        "h2_count": h2_count,
        "h3_count": h3_count,
        "hr_count": hr_count,
        "blockquote_count": blockquote_count,
        "table_count": table_count,
        "code_fence_pairs": code_fence_markers // 2,
        "unbalanced_code_fence": (code_fence_markers % 2) == 1,
        "image_ref_count": image_ref_count,
        "total_link_count": len(links),
        "internal_md_link_count": len(internal_md_targets),
        "resolved_internal_md_link_count": len(resolved_internal_md_targets),
        "lines_with_internal_md_link": lines_with_internal_md_link,
        "resolved_target_hashes": [
            hashlib.sha256(t.encode("utf-8")).hexdigest()[:16] for t in resolved_internal_md_targets
        ],
        "has_html_tags": bool(_RE_HTML_TAG.search(norm_text)),
        "iso_date_count": len(iso_dates),
        "iso_timestamp_count": len(iso_timestamps),
        "slash_date_count": len(_RE_SLASH_DATE.findall(norm_text)),
        "time_token_count": len(_RE_TIME.findall(norm_text)),
        "has_doi": bool(_RE_DOI.search(norm_text)),
        "has_ticket_code_in_top": bool(ticket_matches),
        "primary_code_hash": primary_code_hash,
        "number_token_count": len(_RE_NUMBER_TOKEN.findall(norm_text)),
        "has_email_pattern": bool(_RE_EMAIL.search(norm_text)),
        "has_phone_pattern": bool(_RE_PHONE.search(norm_text)),
        "has_url_pattern": bool(_RE_URL.search(norm_text)),
        "language_signal": detect_language_signal(norm_text),
        "is_index_named": is_index_named,
        "is_index_structural": is_index_structural,
        "norm_content_hash": norm_content_hash,
    }


def extract_docx_features(path: Path) -> dict[str, Any]:
    features: dict[str, Any] = {
        "valid_zip": False,
        "has_document_xml": False,
        "xml_parse_error": False,
    }
    if not zipfile.is_zipfile(path):
        return features

    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            features["valid_zip"] = True
            features["zip_entry_count"] = len(names)
            features["has_document_xml"] = "word/document.xml" in names

            media_entries = [
                n for n in names if n.startswith("word/media/") and not n.endswith("/")
            ]
            media_ext_counts = Counter(Path(n).suffix.lower() or "<no_ext>" for n in media_entries)
            features["media_entry_count"] = len(media_entries)
            features["media_extensions"] = dict(media_ext_counts)

            features["header_xml_count"] = sum(
                1 for n in names if re.match(r"^word/header\d*\.xml$", n)
            )
            features["footer_xml_count"] = sum(
                1 for n in names if re.match(r"^word/footer\d*\.xml$", n)
            )
            features["has_footnotes"] = "word/footnotes.xml" in names
            features["has_endnotes"] = "word/endnotes.xml" in names
            features["has_comments"] = "word/comments.xml" in names

            core_presence: dict[str, bool] = {}
            if "docProps/core.xml" in names:
                core_root = ET.fromstring(zf.read("docProps/core.xml"))
                for tag_name, xpath in (
                    ("title", "dc:title"),
                    ("creator", "dc:creator"),
                    ("subject", "dc:subject"),
                    ("description", "dc:description"),
                    ("last_modified_by", "cp:lastModifiedBy"),
                    ("created", "dcterms:created"),
                    ("modified", "dcterms:modified"),
                ):
                    elem = core_root.find(xpath, _OOXML_NS)
                    core_presence[tag_name] = bool(elem is not None and (elem.text or "").strip())
            features["core_metadata_presence"] = core_presence

            app_stats: dict[str, int | None] = {
                "cached_pages": None,
                "cached_words": None,
                "cached_paragraphs": None,
            }
            if "docProps/app.xml" in names:
                app_root = ET.fromstring(zf.read("docProps/app.xml"))
                for key, tag in (
                    ("cached_pages", "ep:Pages"),
                    ("cached_words", "ep:Words"),
                    ("cached_paragraphs", "ep:Paragraphs"),
                ):
                    elem = app_root.find(tag, _OOXML_NS)
                    if elem is not None and elem.text and elem.text.strip().isdigit():
                        app_stats[key] = int(elem.text.strip())
            features["app_properties"] = app_stats

            if not features["has_document_xml"]:
                return features

            doc_root = ET.fromstring(zf.read("word/document.xml"))
            w_ns = _OOXML_NS["w"]
            wp_ns = _OOXML_NS["wp"]

            paragraphs = doc_root.findall(f".//{{{w_ns}}}p")
            non_empty_paragraphs = 0
            heading_paragraphs = 0
            list_paragraphs = 0
            text_parts: list[str] = []

            for para in paragraphs:
                p_texts = [t.text for t in para.findall(f".//{{{w_ns}}}t") if t.text]
                joined = "".join(p_texts).strip()
                if joined:
                    non_empty_paragraphs += 1
                    text_parts.append(joined)
                p_style = para.find(f"./{{{w_ns}}}pPr/{{{w_ns}}}pStyle")
                if p_style is not None:
                    style_val = p_style.attrib.get(f"{{{w_ns}}}val", "").lower()
                    if any(k in style_val for k in ("heading", "title", "subtitle", "judul")):
                        heading_paragraphs += 1
                if para.find(f"./{{{w_ns}}}pPr/{{{w_ns}}}numPr") is not None:
                    list_paragraphs += 1

            tables = doc_root.findall(f".//{{{w_ns}}}tbl")
            nested_tables = sum(len(tbl.findall(f".//{{{w_ns}}}tbl")) for tbl in tables)
            table_rows = doc_root.findall(f".//{{{w_ns}}}tr")
            merged_h = len(doc_root.findall(f".//{{{w_ns}}}gridSpan"))
            merged_v = len(doc_root.findall(f".//{{{w_ns}}}vMerge"))
            drawings = len(doc_root.findall(f".//{{{w_ns}}}drawing"))
            picts = len(doc_root.findall(f".//{{{w_ns}}}pict"))
            textboxes = len(doc_root.findall(f".//{{{w_ns}}}txbxContent"))
            tracked_ins = len(doc_root.findall(f".//{{{w_ns}}}ins"))
            tracked_del = len(doc_root.findall(f".//{{{w_ns}}}del"))

            doc_prs = doc_root.findall(f".//{{{wp_ns}}}docPr")
            images_with_alt = sum(1 for d in doc_prs if (d.attrib.get("descr", "") or "").strip())

            full_text = "\n".join(text_parts)
            words = _RE_WORD.findall(full_text)
            features.update(
                {
                    "paragraph_count": len(paragraphs),
                    "non_empty_paragraph_count": non_empty_paragraphs,
                    "heading_paragraph_count": heading_paragraphs,
                    "list_paragraph_count": list_paragraphs,
                    "table_count": len(tables),
                    "nested_table_count": nested_tables,
                    "table_row_count": len(table_rows),
                    "merged_horizontal_cells": merged_h,
                    "merged_vertical_cells": merged_v,
                    "drawing_count": drawings,
                    "pict_count": picts,
                    "docpr_count": len(doc_prs),
                    "images_with_alt_text": images_with_alt,
                    "textbox_count": textboxes,
                    "tracked_insertions": tracked_ins,
                    "tracked_deletions": tracked_del,
                    "char_count": len(full_text),
                    "word_count": len(words),
                    "number_token_count": len(_RE_NUMBER_TOKEN.findall(full_text)),
                    "has_doi": bool(_RE_DOI.search(full_text)),
                    "has_email_pattern": bool(_RE_EMAIL.search(full_text)),
                    "has_phone_pattern": bool(_RE_PHONE.search(full_text)),
                    "has_url_pattern": bool(_RE_URL.search(full_text)),
                    "language_signal": detect_language_signal(full_text),
                    "norm_content_hash": hashlib.sha256(
                        re.sub(r"\s+", " ", full_text).encode("utf-8")
                    ).hexdigest(),
                }
            )
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError):
        features["xml_parse_error"] = True
    return features


def extract_pdf_features_stdlib(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    header_valid = raw.startswith(b"%PDF-")
    page_marker_count = len(re.findall(rb"/Type\s*/Page\b", raw))
    has_font = bool(re.search(rb"/Font\b", raw))
    has_image = bool(re.search(rb"/Subtype\s*/Image\b", raw))
    is_encrypted = bool(re.search(rb"/Encrypt\b", raw))
    return {
        "valid_pdf_header": header_valid,
        "approx_page_count": page_marker_count,
        "has_font_marker": has_font,
        "has_image_marker": has_image,
        "is_encrypted": is_encrypted,
        "suspected_scanned_or_no_text": header_valid and (not has_font) and has_image,
    }


def folder_aliases_for(rel_pairs: list[tuple[str, Path]], dataset_id: str) -> dict[str, str]:
    # Build deterministic anonymized top-level folder labels (never expose raw directory names)
    raw_folder_counts: Counter[str] = Counter()
    for sid, _ in rel_pairs:
        parts = sid.split("/")
        top_bucket = "<root>" if len(parts) == 1 else parts[0]
        raw_folder_counts[top_bucket] += 1

    def _folder_sort_key(item: tuple[str, int]) -> tuple[int, int, str]:
        name, count = item
        is_root = 0 if name == "<root>" else 1
        hashed = hashlib.sha256(f"{dataset_id}::folder::{name}".encode()).hexdigest()
        return (is_root, -count, hashed)

    folder_alias: dict[str, str] = {}
    folder_idx = 0
    for raw_name, _ in sorted(raw_folder_counts.items(), key=_folder_sort_key):
        if raw_name == "<root>":
            folder_alias[raw_name] = "root_level"
        else:
            folder_idx += 1
            folder_alias[raw_name] = f"subfolder_{folder_idx:02d}"

    return folder_alias


def profile_dataset(
    source_root: Path,
    *,
    dataset_id: str,
    dataset_name: str | None,
    adapter: str | None,
    configured_extensions: list[str],
    recursive: bool = True,
) -> dict[str, Any]:
    if not source_root.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {source_root}")

    configured_ext_set = {e.lower() for e in configured_extensions}
    prior_boilerplate_ext_set = {".pdf", ".txt"}

    gitkeep_ignored = 0
    symlink_count = 0
    unreadable_count = 0
    access_errors = 0
    discovered_files: list[Path] = []

    directories = [source_root]
    while directories:
        try:
            for entry in directories.pop().iterdir():
                mode = entry.lstat().st_mode
                if stat.S_ISLNK(mode) or entry.is_junction():
                    symlink_count += 1
                elif recursive and stat.S_ISDIR(mode):
                    directories.append(entry)
                elif stat.S_ISREG(mode):
                    if entry.name == ".gitkeep":
                        gitkeep_ignored += 1
                    else:
                        discovered_files.append(entry)
        except OSError:
            access_errors += 1

    # Sort deterministically by relative POSIX source_id
    rel_pairs: list[tuple[str, Path]] = sorted(
        ((p.relative_to(source_root).as_posix(), p) for p in discovered_files),
        key=lambda item: item[0],
    )
    known_posix_set = {sid for sid, _ in rel_pairs}

    folder_alias = folder_aliases_for(rel_pairs, dataset_id)

    # Aggregate accumulators
    ext_counts: Counter[str] = Counter()
    raw_ext_case_mismatch = 0
    no_ext_count = 0
    dotfile_count = 0
    os_hidden_attr_count = 0
    os_system_attr_count = 0
    os_hidden_by_ext: Counter[str] = Counter()
    depth_counts: Counter[int] = Counter()
    depth_by_doc_class: dict[str, Counter[int]] = defaultdict(Counter)
    path_lengths: list[int] = []
    paths_with_spaces = 0
    paths_with_non_ascii = 0
    casefold_source_ids: Counter[str] = Counter()

    sizes_all: list[int] = []
    sizes_supported: list[int] = []
    sizes_by_ext: dict[str, list[int]] = defaultdict(list)
    size_buckets_all: Counter[str] = Counter()
    empty_files_total = 0
    empty_files_by_ext: Counter[str] = Counter()

    supported_configured_count = 0
    unsupported_configured_count = 0
    supported_prior_count = 0
    unsupported_prior_count = 0

    sha256_groups_all: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sha256_groups_supported: dict[str, list[dict[str, Any]]] = defaultdict(list)
    norm_hash_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    folder_summary: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "total_files": 0,
            "supported_files": 0,
            "unsupported_files": 0,
            "by_extension": Counter(),
            "by_doc_class": Counter(),
            "sizes": [],
            "docx_media_entries": 0,
        }
    )

    md_records: list[dict[str, Any]] = []
    docx_records: list[dict[str, Any]] = []
    pdf_records: list[dict[str, Any]] = []
    other_ext_records: Counter[str] = Counter()

    doc_class_counts: Counter[str] = Counter()
    all_resolved_md_target_hashes: set[str] = set()
    non_index_md_source_hashes: set[str] = set()

    for source_id, file_path in rel_pairs:
        parts = source_id.split("/")
        depth = len(parts) - 1
        top_raw = "<root>" if depth == 0 else parts[0]
        f_label = folder_alias[top_raw]

        depth_counts[depth] += 1
        path_lengths.append(len(source_id))
        if " " in source_id:
            paths_with_spaces += 1
        if not source_id.isascii():
            paths_with_non_ascii += 1
        casefold_source_ids[source_id.casefold()] += 1

        raw_suffix = file_path.suffix
        norm_ext = raw_suffix.lower() if raw_suffix else "<no_ext>"
        if not raw_suffix:
            no_ext_count += 1
        elif raw_suffix != norm_ext:
            raw_ext_case_mismatch += 1

        ext_counts[norm_ext] += 1
        is_supported = norm_ext in configured_ext_set
        if is_supported:
            supported_configured_count += 1
        else:
            unsupported_configured_count += 1
        if norm_ext in prior_boilerplate_ext_set:
            supported_prior_count += 1
        else:
            unsupported_prior_count += 1

        try:
            stat_res = file_path.stat()
            file_size = stat_res.st_size
            file_hash = sha256_streaming(file_path)
        except OSError:
            unreadable_count += 1
            continue

        is_dot, is_hidden_attr, is_sys_attr = check_os_hidden_flags(stat_res, file_path.name)
        if is_dot:
            dotfile_count += 1
        if is_hidden_attr:
            os_hidden_attr_count += 1
            os_hidden_by_ext[norm_ext] += 1
        if is_sys_attr:
            os_system_attr_count += 1

        sizes_all.append(file_size)
        if is_supported:
            sizes_supported.append(file_size)
        sizes_by_ext[norm_ext].append(file_size)
        size_buckets_all[size_bucket(file_size)] += 1
        if file_size == 0:
            empty_files_total += 1
            empty_files_by_ext[norm_ext] += 1

        doc_class = "other_unsupported"
        norm_hash: str | None = None
        if norm_ext == ".md":
            md_feat = extract_markdown_features(file_path, source_id, known_posix_set)
            doc_class = "markdown_index" if md_feat["is_index_structural"] else "markdown_ticket"
            md_feat["doc_class"] = doc_class
            md_feat["file_size"] = file_size
            md_feat["folder_label"] = f_label
            md_records.append(md_feat)
            norm_hash = md_feat["norm_content_hash"]
            if doc_class == "markdown_index":
                all_resolved_md_target_hashes.update(md_feat["resolved_target_hashes"])
            else:
                non_index_md_source_hashes.add(
                    hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:16]
                )
        elif norm_ext == ".docx":
            docx_feat = extract_docx_features(file_path)
            doc_class = "docx_manual"
            docx_feat["doc_class"] = doc_class
            docx_feat["file_size"] = file_size
            docx_feat["folder_label"] = f_label
            docx_records.append(docx_feat)
            norm_hash = docx_feat.get("norm_content_hash")
            folder_summary[f_label]["docx_media_entries"] += docx_feat.get("media_entry_count", 0)
        elif norm_ext == ".pdf":
            pdf_feat = extract_pdf_features_stdlib(file_path)
            doc_class = "pdf_document"
            pdf_feat["file_size"] = file_size
            pdf_feat["folder_label"] = f_label
            pdf_records.append(pdf_feat)
        else:
            if norm_ext == ".ini":
                doc_class = "os_hidden_or_ini_metadata"
            other_ext_records[norm_ext] += 1

        doc_class_counts[doc_class] += 1
        depth_by_doc_class[doc_class][depth] += 1
        folder_summary[f_label]["total_files"] += 1
        if is_supported:
            folder_summary[f_label]["supported_files"] += 1
        else:
            folder_summary[f_label]["unsupported_files"] += 1
        folder_summary[f_label]["by_extension"][norm_ext] += 1
        folder_summary[f_label]["by_doc_class"][doc_class] += 1
        folder_summary[f_label]["sizes"].append(file_size)

        dup_entry = {"ext": norm_ext, "doc_class": doc_class, "folder_label": f_label}
        sha256_groups_all[file_hash].append(dup_entry)
        if is_supported:
            sha256_groups_supported[file_hash].append(dup_entry)
        if norm_hash is not None:
            norm_hash_groups[norm_hash].append(dup_entry)

    def _summarize_dup_groups(groups: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        dups = [grp for grp in groups.values() if len(grp) > 1]
        by_ext: Counter[str] = Counter()
        cross_folder = 0
        same_folder = 0
        for grp in dups:
            for item in grp:
                by_ext[item["ext"]] += 1
            if len({item["folder_label"] for item in grp}) > 1:
                cross_folder += 1
            else:
                same_folder += 1
        return {
            "total_hashed_files": sum(len(g) for g in groups.values()),
            "unique_content_hashes": len(groups),
            "duplicate_hash_groups": len(dups),
            "files_in_duplicate_groups": sum(len(g) for g in dups),
            "excess_duplicate_copies": sum(len(g) - 1 for g in dups),
            "duplicate_files_by_extension": dict(sorted(by_ext.items())),
            "same_folder_duplicate_groups": same_folder,
            "cross_folder_duplicate_groups": cross_folder,
        }

    norm_dup_groups = [grp for grp in norm_hash_groups.values() if len(grp) > 1]

    # Markdown aggregate summaries
    md_tickets = [r for r in md_records if r["doc_class"] == "markdown_ticket"]
    md_indices = [r for r in md_records if r["doc_class"] == "markdown_index"]

    def _agg_md_subset(records: list[dict[str, Any]]) -> dict[str, Any]:
        if not records:
            return {"count": 0}
        code_hashes = [r["primary_code_hash"] for r in records if r["primary_code_hash"]]
        return {
            "count": len(records),
            "utf8_valid_count": sum(1 for r in records if r["utf8_valid"]),
            "bom_count": sum(1 for r in records if r["has_bom"]),
            "null_byte_count": sum(1 for r in records if r["has_null_bytes"]),
            "replacement_char_count": sum(1 for r in records if r["has_replacement_char"]),
            "whitespace_only_count": sum(1 for r in records if r["is_whitespace_only"]),
            "line_endings": dict(Counter(r["line_ending"] for r in records)),
            "file_size_bytes": summarize_numeric([r["file_size"] for r in records]),
            "char_count": summarize_numeric([r["char_count"] for r in records]),
            "word_count": summarize_numeric([r["word_count"] for r in records]),
            "line_count": summarize_numeric([r["line_count"] for r in records]),
            "metadata_signals": {
                "has_yaml_frontmatter": sum(1 for r in records if r["has_yaml_frontmatter"]),
                "has_h1_heading": sum(1 for r in records if r["h1_count"] > 0),
                "has_h2_heading": sum(1 for r in records if r["h2_count"] > 0),
                "has_h3_heading": sum(1 for r in records if r["h3_count"] > 0),
                "has_bold_kv_in_top_35_lines": sum(
                    1 for r in records if r["bold_kv_top_count"] > 0
                ),
                "has_bullet_kv_in_top_35_lines": sum(
                    1 for r in records if r["bullet_kv_top_count"] > 0
                ),
                "has_plain_kv_in_top_35_lines": sum(
                    1 for r in records if r["plain_kv_top_count"] > 0
                ),
                "has_iso_date": sum(1 for r in records if r["iso_date_count"] > 0),
                "has_iso_timestamp": sum(1 for r in records if r["iso_timestamp_count"] > 0),
                "iso_timestamps_per_file": summarize_numeric(
                    [r["iso_timestamp_count"] for r in records]
                ),
                "has_slash_date": sum(1 for r in records if r["slash_date_count"] > 0),
                "has_time_token": sum(1 for r in records if r["time_token_count"] > 0),
                "has_doi": sum(1 for r in records if r["has_doi"]),
                "has_ticket_code_in_top": sum(1 for r in records if r["has_ticket_code_in_top"]),
                "files_with_primary_code_pattern": len(code_hashes),
                "unique_primary_code_patterns": len(set(code_hashes)),
            },
            "layout_signals": {
                "h2_sections_per_file": summarize_numeric([r["h2_count"] for r in records]),
                "h3_sections_per_file": summarize_numeric([r["h3_count"] for r in records]),
                "hr_separators_per_file": summarize_numeric([r["hr_count"] for r in records]),
                "blockquote_lines_per_file": summarize_numeric(
                    [r["blockquote_count"] for r in records]
                ),
                "files_with_markdown_table": sum(1 for r in records if r["table_count"] > 0),
                "files_with_code_fence": sum(1 for r in records if r["code_fence_pairs"] > 0),
                "files_with_unbalanced_code_fence": sum(
                    1 for r in records if r["unbalanced_code_fence"]
                ),
                "files_with_image_ref": sum(1 for r in records if r["image_ref_count"] > 0),
                "total_image_refs": sum(r["image_ref_count"] for r in records),
                "files_with_html_tags": sum(1 for r in records if r["has_html_tags"]),
                "files_with_numbers": sum(1 for r in records if r["number_token_count"] > 0),
                "files_with_internal_md_links": sum(
                    1 for r in records if r["internal_md_link_count"] > 0
                ),
                "total_internal_md_links": sum(r["internal_md_link_count"] for r in records),
                "resolved_internal_md_links": sum(
                    r["resolved_internal_md_link_count"] for r in records
                ),
                "lines_with_internal_md_link_total": sum(
                    r["lines_with_internal_md_link"] for r in records
                ),
                "non_empty_lines_total": sum(r["non_empty_line_count"] for r in records),
            },
            "privacy_indicators": {
                "files_with_email_pattern": sum(1 for r in records if r["has_email_pattern"]),
                "files_with_id_phone_pattern": sum(1 for r in records if r["has_phone_pattern"]),
                "files_with_url_pattern": sum(1 for r in records if r["has_url_pattern"]),
            },
            "language_signals": dict(Counter(r["language_signal"] for r in records)),
        }

    # DOCX aggregate summary
    docx_agg: dict[str, Any] = {"count": len(docx_records)}
    if docx_records:
        media_ext_total: Counter[str] = Counter()
        core_field_totals: Counter[str] = Counter()
        for rec in docx_records:
            media_ext_total.update(rec.get("media_extensions", {}))
            for k, present in rec.get("core_metadata_presence", {}).items():
                if present:
                    core_field_totals[k] += 1
        valid_docx = [
            r for r in docx_records if r.get("has_document_xml") and not r.get("xml_parse_error")
        ]
        cached_pages = [
            r["app_properties"]["cached_pages"]
            for r in valid_docx
            if r["app_properties"]["cached_pages"] is not None
        ]
        cached_words = [
            r["app_properties"]["cached_words"]
            for r in valid_docx
            if r["app_properties"]["cached_words"] is not None
        ]
        docx_agg.update(
            {
                "valid_zip_count": sum(1 for r in docx_records if r.get("valid_zip")),
                "has_document_xml_count": sum(1 for r in docx_records if r.get("has_document_xml")),
                "xml_parse_error_count": sum(1 for r in docx_records if r.get("xml_parse_error")),
                "file_size_bytes": summarize_numeric([r["file_size"] for r in docx_records]),
                "char_count": summarize_numeric([r.get("char_count", 0) for r in valid_docx]),
                "word_count": summarize_numeric([r.get("word_count", 0) for r in valid_docx]),
                "paragraph_count": summarize_numeric(
                    [r.get("paragraph_count", 0) for r in valid_docx]
                ),
                "non_empty_paragraph_count": summarize_numeric(
                    [r.get("non_empty_paragraph_count", 0) for r in valid_docx]
                ),
                "heading_paragraph_count": summarize_numeric(
                    [r.get("heading_paragraph_count", 0) for r in valid_docx]
                ),
                "list_paragraph_count": summarize_numeric(
                    [r.get("list_paragraph_count", 0) for r in valid_docx]
                ),
                "table_count": summarize_numeric([r.get("table_count", 0) for r in valid_docx]),
                "nested_table_total": sum(r.get("nested_table_count", 0) for r in valid_docx),
                "table_row_total": sum(r.get("table_row_count", 0) for r in valid_docx),
                "merged_horizontal_cells_total": sum(
                    r.get("merged_horizontal_cells", 0) for r in valid_docx
                ),
                "merged_vertical_cells_total": sum(
                    r.get("merged_vertical_cells", 0) for r in valid_docx
                ),
                "media_entries": summarize_numeric(
                    [r.get("media_entry_count", 0) for r in valid_docx]
                ),
                "media_extensions": dict(media_ext_total),
                "drawing_references_total": sum(r.get("drawing_count", 0) for r in valid_docx),
                "pict_references_total": sum(r.get("pict_count", 0) for r in valid_docx),
                "docpr_total": sum(r.get("docpr_count", 0) for r in valid_docx),
                "images_with_alt_text_total": sum(
                    r.get("images_with_alt_text", 0) for r in valid_docx
                ),
                "textbox_total": sum(r.get("textbox_count", 0) for r in valid_docx),
                "tracked_insertions_total": sum(r.get("tracked_insertions", 0) for r in valid_docx),
                "tracked_deletions_total": sum(r.get("tracked_deletions", 0) for r in valid_docx),
                "files_with_headers": sum(
                    1 for r in valid_docx if r.get("header_xml_count", 0) > 0
                ),
                "files_with_footers": sum(
                    1 for r in valid_docx if r.get("footer_xml_count", 0) > 0
                ),
                "files_with_footnotes": sum(1 for r in valid_docx if r.get("has_footnotes")),
                "files_with_comments": sum(1 for r in valid_docx if r.get("has_comments")),
                "core_metadata_presence_counts": dict(core_field_totals),
                "cached_app_pages_non_authoritative": summarize_numeric(cached_pages),
                "cached_app_words_non_authoritative": summarize_numeric(cached_words),
                "files_with_numbers": sum(
                    1 for r in valid_docx if r.get("number_token_count", 0) > 0
                ),
                "files_with_doi": sum(1 for r in valid_docx if r.get("has_doi")),
                "privacy_indicators": {
                    "files_with_email_pattern": sum(
                        1 for r in valid_docx if r.get("has_email_pattern")
                    ),
                    "files_with_id_phone_pattern": sum(
                        1 for r in valid_docx if r.get("has_phone_pattern")
                    ),
                    "files_with_url_pattern": sum(
                        1 for r in valid_docx if r.get("has_url_pattern")
                    ),
                },
                "language_signals": dict(Counter(r.get("language_signal") for r in valid_docx)),
            }
        )

    pdf_agg: dict[str, Any] = {
        "count": len(pdf_records),
        "visual_inspection_needed": any(
            r.get("suspected_scanned_or_no_text") or r.get("is_encrypted") for r in pdf_records
        ),
        "valid_pdf_header_count": sum(1 for r in pdf_records if r.get("valid_pdf_header")),
        "suspected_scanned_count": sum(
            1 for r in pdf_records if r.get("suspected_scanned_or_no_text")
        ),
        "encrypted_count": sum(1 for r in pdf_records if r.get("is_encrypted")),
        "has_font_marker_count": sum(1 for r in pdf_records if r.get("has_font_marker")),
        "has_image_marker_count": sum(1 for r in pdf_records if r.get("has_image_marker")),
    }

    folder_breakdown_clean: dict[str, Any] = {}
    for f_label in sorted(folder_summary):
        entry = folder_summary[f_label]
        folder_breakdown_clean[f_label] = {
            "total_files": entry["total_files"],
            "supported_files": entry["supported_files"],
            "unsupported_files": entry["unsupported_files"],
            "by_extension": dict(sorted(entry["by_extension"].items())),
            "by_doc_class": dict(sorted(entry["by_doc_class"].items())),
            "size_bytes": summarize_numeric(entry["sizes"]),
            "docx_media_entries": entry["docx_media_entries"],
        }

    tickets_referenced_by_indices = len(non_index_md_source_hashes & all_resolved_md_target_hashes)

    return {
        "schema_version": "1.1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "privacy_mode": "aggregate_only_no_raw_content_or_filenames",
        "config_snapshot": {
            "dataset_id": dataset_id,
            "dataset_name": dataset_name,
            "adapter": adapter,
            "recursive": recursive,
            "allowed_extensions": sorted(configured_ext_set),
            "hash_algorithm": "sha256",
        },
        "identity_scheme": (
            "dataset_id + relative POSIX source_id (local only; redacted from output)"
        ),
        "scan_summary": {
            "recursive": recursive,
            "total_candidate_files_excluding_gitkeep": len(rel_pairs),
            "gitkeep_ignored_count": gitkeep_ignored,
            "symlink_count": symlink_count,
            "unreadable_file_count": unreadable_count,
            "directory_access_errors": access_errors,
            "dotfiles_excluding_gitkeep": dotfile_count,
            "os_hidden_attribute_files": os_hidden_attr_count,
            "os_system_attribute_files": os_system_attr_count,
            "os_hidden_attribute_by_extension": dict(sorted(os_hidden_by_ext.items())),
            "unique_source_ids": len(known_posix_set),
            "casefold_source_id_collisions": sum(
                1 for cnt in casefold_source_ids.values() if cnt > 1
            ),
            "directory_depth_distribution": {str(k): v for k, v in sorted(depth_counts.items())},
            "directory_depth_by_doc_class": {
                cls: {str(d): c for d, c in sorted(cnt.items())}
                for cls, cnt in sorted(depth_by_doc_class.items())
            },
            "relative_path_length_chars": summarize_numeric(path_lengths),
            "paths_with_spaces": paths_with_spaces,
            "paths_with_non_ascii": paths_with_non_ascii,
            "anonymized_top_level_buckets": len(folder_breakdown_clean),
        },
        "formats_and_config_alignment": {
            "configured_allowed_extensions": sorted(configured_ext_set),
            "prior_boilerplate_extensions": sorted(prior_boilerplate_ext_set),
            "counts_by_normalized_extension": dict(sorted(ext_counts.items())),
            "files_without_extension": no_ext_count,
            "extension_case_mismatch_count": raw_ext_case_mismatch,
            "vs_current_configured_extensions": {
                "supported_count": supported_configured_count,
                "unsupported_count": unsupported_configured_count,
            },
            "vs_prior_boilerplate_extensions": {
                "supported_count": supported_prior_count,
                "unsupported_count": unsupported_prior_count,
            },
            "counts_by_document_class": dict(sorted(doc_class_counts.items())),
            "empty_zero_byte_files_total": empty_files_total,
            "empty_zero_byte_files_by_extension": dict(sorted(empty_files_by_ext.items())),
            "other_extensions_counts": dict(sorted(other_ext_records.items())),
        },
        "size_distribution_bytes": {
            "overall_all_candidates": summarize_numeric(sizes_all),
            "supported_only": summarize_numeric(sizes_supported),
            "histogram_all_candidates": dict(size_buckets_all),
            "by_extension": {
                ext: summarize_numeric(vals) for ext, vals in sorted(sizes_by_ext.items())
            },
        },
        "exact_duplicate_content_profiling_only": {
            "hash_algorithm": "sha256",
            "all_candidates_incl_unsupported": _summarize_dup_groups(sha256_groups_all),
            "supported_extensions_only": _summarize_dup_groups(sha256_groups_supported),
            "whitespace_normalized_text_duplicate_groups": len(norm_dup_groups),
        },
        "anonymized_folder_breakdown": folder_breakdown_clean,
        "markdown_profile": {
            "all_markdown": _agg_md_subset(md_records),
            "tickets_non_index": _agg_md_subset(md_tickets),
            "index_like": _agg_md_subset(md_indices),
            "index_to_ticket_linkage": {
                "non_index_markdown_count": len(non_index_md_source_hashes),
                "unique_targets_resolved_from_indices": len(all_resolved_md_target_hashes),
                "non_index_tickets_referenced_by_indices": tickets_referenced_by_indices,
                "unreferenced_non_index_tickets": len(non_index_md_source_hashes)
                - tickets_referenced_by_indices,
            },
        },
        "docx_profile": docx_agg,
        "pdf_profile": pdf_agg,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate-only profiler for local JOSS dataset.")
    parser.add_argument(
        "--config",
        type=Path,
        default=get_project_root() / "configs" / "datasets" / "joss.yaml",
        help="Path to dataset YAML config.",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Optional override for source directory.",
    )
    parser.add_argument(
        "--dataset-id",
        type=str,
        default=None,
        help="Optional override for dataset_id.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=get_project_root()
        / "analysis"
        / "dataset_profiling"
        / "joss_profile_aggregate.json",
        help="Path to write aggregate JSON profile.",
    )
    args = parser.parse_args(argv)

    cfg = load_dataset_config(args.config)
    profile = profile_dataset(
        args.source_dir or cfg.source.path,
        dataset_id=args.dataset_id or cfg.dataset.id,
        dataset_name=cfg.dataset.name,
        adapter=cfg.dataset.adapter,
        configured_extensions=cfg.ingestion.allowed_extensions,
        recursive=cfg.source.recursive,
    )

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Print ONLY aggregate summary (zero filenames, zero raw text)
    scan = profile["scan_summary"]
    fmt = profile["formats_and_config_alignment"]
    dup_all = profile["exact_duplicate_content_profiling_only"]["all_candidates_incl_unsupported"]
    dup_sup = profile["exact_duplicate_content_profiling_only"]["supported_extensions_only"]
    md_t = profile["markdown_profile"]["tickets_non_index"]
    docx = profile["docx_profile"]
    pdf = profile["pdf_profile"]
    summary_stdout = {
        "dataset_id": profile["config_snapshot"]["dataset_id"],
        "dataset_name": profile["config_snapshot"]["dataset_name"],
        "configured_extensions": fmt["configured_allowed_extensions"],
        "total_candidates_excl_gitkeep": scan["total_candidate_files_excluding_gitkeep"],
        "gitkeep_ignored": scan["gitkeep_ignored_count"],
        "os_hidden_attribute_files": scan["os_hidden_attribute_files"],
        "os_hidden_by_ext": scan["os_hidden_attribute_by_extension"],
        "extensions": fmt["counts_by_normalized_extension"],
        "doc_classes": fmt["counts_by_document_class"],
        "vs_current_configured": fmt["vs_current_configured_extensions"],
        "vs_prior_boilerplate": fmt["vs_prior_boilerplate_extensions"],
        "empty_zero_byte": fmt["empty_zero_byte_files_total"],
        "exact_dup_groups_all": dup_all["duplicate_hash_groups"],
        "exact_dup_groups_supported": dup_sup["duplicate_hash_groups"],
        "ticket_bold_kv_top": md_t["metadata_signals"]["has_bold_kv_in_top_35_lines"],
        "ticket_bullet_kv_top": md_t["metadata_signals"]["has_bullet_kv_in_top_35_lines"],
        "ticket_timestamps_p50_p95_max": {
            "p50": md_t["metadata_signals"]["iso_timestamps_per_file"]["median"],
            "p95": md_t["metadata_signals"]["iso_timestamps_per_file"]["p95"],
            "max": md_t["metadata_signals"]["iso_timestamps_per_file"]["max"],
        },
        "ticket_privacy_email_phone_url": md_t["privacy_indicators"],
        "docx_total_media_entries": docx.get("media_entries", {}).get("total", 0),
        "pdf_count": pdf["count"],
        "pdf_visual_inspection_needed": pdf["visual_inspection_needed"],
    }
    print(json.dumps(summary_stdout, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
