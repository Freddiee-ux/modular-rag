"""Deterministic, privacy-safe 40-sample selector for Milestone M0 (JOSS pilot).

Selects 40 documents per IMPLEMENTATION-PLAN.md:
- 29 Markdown tickets stratified across all 4 top-level folders (short, long-history,
  numeric-dense, structural edge-case, and typical strata)
- 4 Markdown index files (100% of index files)
- 7 DOCX manuals (100% of manuals, covering all 451 embedded visual media entries)

Privacy guarantee:
- Default output (JSON summary + stdout) emits ONLY anonymized sample IDs
  and structural attributes.
- Never prints or writes raw document content, filenames, directory names,
  or relative paths into tracked repository directories.
- Authorized local annotators may pass ``--write-local-manifest <path-outside-repository>``
  to materialize a local-only ``sample_id -> (dataset_id, source_id)`` mapping.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from profile_joss import (
    extract_docx_features,
    extract_markdown_features,
    folder_aliases_for,
    sha256_streaming,
    summarize_numeric,
)

from rag.core.config import get_project_root, load_dataset_config
from rag.ingestion.discovery import discover_local_files

DEFAULT_SEED = "m0-joss-sample40-v1"
TARGET_TICKET_TOTAL = 29


def _stable_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _allocate_ticket_quotas(
    folder_ticket_counts: dict[str, int],
    target_total: int,
) -> dict[str, int]:
    """Allocate target_total tickets across folders ensuring all small folders are well-covered."""
    folders = sorted(folder_ticket_counts)
    total_available = sum(folder_ticket_counts.values())
    if total_available <= target_total:
        return dict(folder_ticket_counts)

    # Guarantee full coverage for very small folders (<= 4 tickets) and >= 4 for small folders
    quotas: dict[str, int] = {}
    remaining_target = target_total
    large_folders: list[str] = []

    for folder in folders:
        count = folder_ticket_counts[folder]
        if count <= 4:
            quotas[folder] = count
            remaining_target -= count
        elif count <= 10:
            take = min(count, 4)
            quotas[folder] = take
            remaining_target -= take
        else:
            large_folders.append(folder)

    if large_folders and remaining_target > 0:
        large_total = sum(folder_ticket_counts[f] for f in large_folders)
        raw_shares = {
            f: remaining_target * folder_ticket_counts[f] / large_total for f in large_folders
        }
        for f in large_folders:
            quotas[f] = int(raw_shares[f])
        allocated_large = sum(quotas[f] for f in large_folders)
        remainder = remaining_target - allocated_large
        # Assign remaining slots by largest fractional remainder (deterministic tie-break on folder)
        by_frac = sorted(
            large_folders,
            key=lambda f: (-(raw_shares[f] - int(raw_shares[f])), f),
        )
        for f in by_frac[:remainder]:
            quotas[f] += 1

    return quotas


def _select_tickets_for_folder(
    tickets: list[dict[str, Any]],
    quota: int,
    seed: str,
) -> list[dict[str, Any]]:
    """Deterministically pick stratified tickets inside one folder."""
    if quota >= len(tickets):
        selected: list[dict[str, Any]] = []
        for rec in sorted(tickets, key=lambda r: r["source_id_hash"]):
            copied = dict(rec)
            copied["selection_stratum"] = "all_in_small_folder"
            selected.append(copied)
        return selected

    picked_hashes: set[str] = set()
    selected = []

    def _take_from_ranked(ranked: list[dict[str, Any]], count: int, stratum: str) -> None:
        taken = 0
        for rec in ranked:
            if taken >= count or len(selected) >= quota:
                break
            if rec["source_id_hash"] in picked_hashes:
                continue
            picked_hashes.add(rec["source_id_hash"])
            copied = dict(rec)
            copied["selection_stratum"] = stratum
            selected.append(copied)
            taken += 1

    # 1. Structural edge cases (HTML tags or mixed-language tickets)
    edge_candidates = sorted(
        [r for r in tickets if r["has_html_tags"] or r["language_signal"] != "indonesian_dominant"],
        key=lambda r: (
            0 if r["has_html_tags"] else 1,
            _stable_hash(f"{seed}::edge::{r['source_id_hash']}"),
        ),
    )
    edge_quota = min(len(edge_candidates), 1 if quota <= 5 else 2)
    _take_from_ranked(edge_candidates, edge_quota, "edge_case_ticket")

    # 2. Long conversation history tickets (highest timestamp_count, then word_count)
    long_quota = max(1, round(quota * 0.30))
    long_ranked = sorted(
        tickets,
        key=lambda r: (
            -r["timestamp_count"],
            -r["word_count"],
            _stable_hash(f"{seed}::long::{r['source_id_hash']}"),
        ),
    )
    _take_from_ranked(long_ranked, long_quota, "long_history_ticket")

    # 3. Short tickets (lowest word_count, then file_size_bytes)
    short_quota = max(1, round(quota * 0.25))
    short_ranked = sorted(
        tickets,
        key=lambda r: (
            r["word_count"],
            r["file_size_bytes"],
            _stable_hash(f"{seed}::short::{r['source_id_hash']}"),
        ),
    )
    _take_from_ranked(short_ranked, short_quota, "short_ticket")

    # 4. Numeric-dense tickets (highest number_token_count / word_count)
    num_quota = max(1, round(quota * 0.25))
    num_ranked = sorted(
        tickets,
        key=lambda r: (
            -(r["number_token_count"] / max(r["word_count"], 1)),
            -r["number_token_count"],
            _stable_hash(f"{seed}::num::{r['source_id_hash']}"),
        ),
    )
    _take_from_ranked(num_ranked, num_quota, "numeric_dense_ticket")

    # 5. Fill remaining slots with median/typical tickets closest to folder median word count
    remaining = quota - len(selected)
    if remaining > 0:
        word_counts = sorted(r["word_count"] for r in tickets)
        median_words = word_counts[len(word_counts) // 2]
        typical_ranked = sorted(
            tickets,
            key=lambda r: (
                abs(r["word_count"] - median_words),
                _stable_hash(f"{seed}::typical::{r['source_id_hash']}"),
            ),
        )
        _take_from_ranked(typical_ranked, remaining, "typical_ticket")

    return selected


def build_sample_selection(
    source_root: Path,
    *,
    dataset_id: str,
    allowed_extensions: list[str],
    recursive: bool,
    seed: str = DEFAULT_SEED,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Return (anonymized_summary_dict, local_only_manifest_rows)."""
    inventory = [
        (path.relative_to(source_root).as_posix(), path)
        for path in discover_local_files(source_root, recursive=recursive)
    ]
    folder_aliases = folder_aliases_for(inventory, dataset_id)
    rel_pairs = [
        (sid, path) for sid, path in inventory if path.suffix.lower() in allowed_extensions
    ]
    known_posix = {sid for sid, _ in rel_pairs}

    tickets_by_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
    indices: list[dict[str, Any]] = []
    manuals: list[dict[str, Any]] = []

    for source_id, file_path in rel_pairs:
        parts = source_id.split("/")
        top_raw = "<root>" if len(parts) == 1 else parts[0]
        folder_label = folder_aliases[top_raw]
        ext = file_path.suffix.lower()
        file_size = file_path.stat().st_size
        content_sha256 = sha256_streaming(file_path)
        source_id_hash = _stable_hash(f"{dataset_id}::{source_id}")

        base_rec: dict[str, Any] = {
            "_local_source_id": source_id,
            "_full_content_sha256": content_sha256,
            "source_id_hash": source_id_hash,
            "folder_label": folder_label,
            "file_extension": ext,
            "file_size_bytes": file_size,
        }

        if ext == ".md":
            md = extract_markdown_features(file_path, source_id, known_posix)
            doc_class = "markdown_index" if md["is_index_structural"] else "markdown_ticket"
            base_rec.update(
                {
                    "doc_class": doc_class,
                    "word_count": md["word_count"],
                    "line_count": md["line_count"],
                    "timestamp_count": md["iso_timestamp_count"],
                    "number_token_count": md["number_token_count"],
                    "has_numbers": md["number_token_count"] > 0,
                    "has_visual_media": md["image_ref_count"] > 0,
                    "media_entry_count": md["image_ref_count"],
                    "table_count": md["table_count"],
                    "textbox_count": 0,
                    "has_html_tags": md["has_html_tags"],
                    "language_signal": md["language_signal"],
                }
            )
            if doc_class == "markdown_index":
                base_rec["selection_stratum"] = "all_indices"
                indices.append(base_rec)
            else:
                tickets_by_folder[folder_label].append(base_rec)
        elif ext == ".docx":
            dx = extract_docx_features(file_path)
            base_rec.update(
                {
                    "doc_class": "docx_manual",
                    "selection_stratum": "all_manuals",
                    "word_count": dx.get("word_count", 0),
                    "line_count": dx.get("non_empty_paragraph_count", 0),
                    "timestamp_count": 0,
                    "number_token_count": dx.get("number_token_count", 0),
                    "has_numbers": dx.get("number_token_count", 0) > 0,
                    "has_visual_media": dx.get("media_entry_count", 0) > 0,
                    "media_entry_count": dx.get("media_entry_count", 0),
                    "table_count": dx.get("table_count", 0),
                    "textbox_count": dx.get("textbox_count", 0),
                    "has_html_tags": False,
                    "language_signal": dx.get("language_signal", "undetermined"),
                }
            )
            manuals.append(base_rec)

    folder_counts = {f: len(recs) for f, recs in tickets_by_folder.items()}
    if len(folder_counts) != 4 or len(indices) != 4 or len(manuals) != 7:
        raise ValueError("Pilot structure changed. Revisit the 40-document sampling plan.")
    quotas = _allocate_ticket_quotas(folder_counts, TARGET_TICKET_TOTAL)
    if sum(quotas.values()) != TARGET_TICKET_TOTAL or not all(quotas.values()):
        raise ValueError("Cannot sample 29 tickets across the four pilot folders.")

    selected_tickets: list[dict[str, Any]] = []
    for folder in sorted(tickets_by_folder):
        selected_tickets.extend(
            _select_tickets_for_folder(tickets_by_folder[folder], quotas[folder], seed)
        )

    # Order deterministically: manuals, indices, then tickets by (folder_label, stratum, hash)
    ordered_all = (
        sorted(manuals, key=lambda r: (r["folder_label"], r["source_id_hash"]))
        + sorted(indices, key=lambda r: (r["folder_label"], r["source_id_hash"]))
        + sorted(
            selected_tickets,
            key=lambda r: (r["folder_label"], r["selection_stratum"], r["source_id_hash"]),
        )
    )

    anonymized_samples: list[dict[str, Any]] = []
    local_manifest_rows: list[dict[str, str]] = []

    for idx, rec in enumerate(ordered_all, start=1):
        sample_id = f"JOSS-M0-{idx:02d}"
        anonymized_samples.append(
            {
                "sample_id": sample_id,
                "doc_class": rec["doc_class"],
                "folder_label": rec["folder_label"],
                "file_extension": rec["file_extension"],
                "selection_stratum": rec["selection_stratum"],
                "file_size_bytes": rec["file_size_bytes"],
                "word_count": rec["word_count"],
                "line_or_paragraph_count": rec["line_count"],
                "timestamp_count": rec["timestamp_count"],
                "number_token_count": rec["number_token_count"],
                "has_numbers": rec["has_numbers"],
                "has_visual_media": rec["has_visual_media"],
                "media_entry_count": rec["media_entry_count"],
                "table_count": rec["table_count"],
                "textbox_count": rec["textbox_count"],
                "has_html_tags": rec["has_html_tags"],
                "language_signal": rec["language_signal"],
                "annotation_binding_status": "pending_m2_raw_version_id",
            }
        )
        local_manifest_rows.append(
            {
                "sample_id": sample_id,
                "dataset_id": dataset_id,
                "source_id": rec["_local_source_id"],
                "content_sha256": rec["_full_content_sha256"],
                "doc_class": rec["doc_class"],
                "selection_stratum": rec["selection_stratum"],
            }
        )

    summary = {
        "schema_version": "1.0",
        "privacy_mode": "anonymized_aggregate_only_no_filenames_or_raw_content",
        "dataset_id": dataset_id,
        "seed": seed,
        "target_composition": {
            "markdown_tickets": TARGET_TICKET_TOTAL,
            "markdown_indices": len(indices),
            "docx_manuals": len(manuals),
            "total": TARGET_TICKET_TOTAL + len(indices) + len(manuals),
        },
        "actual_composition": {
            "total_selected": len(anonymized_samples),
            "by_doc_class": dict(
                sorted(Counter(s["doc_class"] for s in anonymized_samples).items())
            ),
            "by_folder_label": dict(
                sorted(Counter(s["folder_label"] for s in anonymized_samples).items())
            ),
            "by_selection_stratum": dict(
                sorted(Counter(s["selection_stratum"] for s in anonymized_samples).items())
            ),
            "ticket_quotas_by_folder": {
                f: {"available": folder_counts[f], "selected": quotas[f]}
                for f in sorted(folder_counts)
            },
        },
        "coverage_checks": {
            "all_four_folders_covered": len({s["folder_label"] for s in anonymized_samples}) == 4,
            "samples_with_numbers": sum(1 for s in anonymized_samples if s["has_numbers"]),
            "samples_with_visual_media": sum(
                1 for s in anonymized_samples if s["has_visual_media"]
            ),
            "total_visual_media_entries_in_sample": sum(
                s["media_entry_count"] for s in anonymized_samples
            ),
            "samples_with_html_tags": sum(1 for s in anonymized_samples if s["has_html_tags"]),
            "selected_ticket_word_count": summarize_numeric(
                [s["word_count"] for s in anonymized_samples if s["doc_class"] == "markdown_ticket"]
            ),
            "selected_ticket_timestamp_count": summarize_numeric(
                [
                    s["timestamp_count"]
                    for s in anonymized_samples
                    if s["doc_class"] == "markdown_ticket"
                ]
            ),
        },
        "reproducibility_note": (
            "Run select_m0_sample.py locally with --write-local-manifest <path-outside-repository> "
            "to map sample_id to local (dataset_id, relative POSIX source_id) for annotation, "
            "then bind annotations to document_versions.version_id after M2 ingestion."
        ),
        "samples": anonymized_samples,
    }
    return summary, local_manifest_rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic, privacy-safe 40-sample selector for JOSS M0."
    )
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
        "--seed",
        type=str,
        default=DEFAULT_SEED,
        help="Deterministic selection seed.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=get_project_root()
        / "analysis"
        / "dataset_profiling"
        / "joss_sample_40_summary.json",
        help="Path to write anonymized sample summary JSON.",
    )
    parser.add_argument(
        "--write-local-manifest",
        type=Path,
        default=None,
        help="Optional non-tracked local path for private sample_id -> source_id manifest.",
    )
    args = parser.parse_args(argv)

    if args.write_local_manifest and args.write_local_manifest.resolve().is_relative_to(
        get_project_root()
    ):
        parser.error("Private manifests must be outside the repository.")
    cfg = load_dataset_config(args.config)
    summary, local_manifest = build_sample_selection(
        args.source_dir or cfg.source.path,
        dataset_id=cfg.dataset.id,
        allowed_extensions=cfg.ingestion.allowed_extensions,
        recursive=cfg.source.recursive,
        seed=args.seed,
    )

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if args.write_local_manifest is not None:
        args.write_local_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.write_local_manifest.write_text(
            json.dumps(
                {
                    "dataset_id": cfg.dataset.id,
                    "seed": args.seed,
                    "count": len(local_manifest),
                    "entries": local_manifest,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    # Print ONLY anonymized aggregate summary
    print(
        json.dumps(
            {
                "dataset_id": summary["dataset_id"],
                "seed": summary["seed"],
                "actual_composition": summary["actual_composition"],
                "coverage_checks": summary["coverage_checks"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
