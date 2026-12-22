"""Runnable stdlib-only FR-07 synthetic evaluator verification for Milestone M0.

Verifies:
1. Synthetic annotation span fidelity against files in ``evaluation/fixtures/synthetic_corpus/``.
2. FR-07.1 annotation validation (rejects answerable questions without facts and inverted spans).
3. FR-07.2/07.3 canonical A/B example (A at ranks 2 & 3, B at rank 7 ->
   Recall@5 = 0.50, Recall@10 = 1.00, RR@10 = 0.50, Complete@10 = True).
4. FR-07.4 failure diagnosis contrasting parsing loss vs rank-17 ranking loss
   (identical Recall@10 = 0.50, but distinct first_loss_stage, evidence preservation,
   indexed_complete_subset denominator, and remediation action).
5. Extended synthetic checks: alternative quote match, cross-chunk span union
   (completing at rank 4 -> RR@10 = 0.25), dataset isolation, numeric tickets,
   generic non-academic fixture, and unanswerable separation.

Note: This is an M0 fixture verification harness, NOT production pipeline code.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

REQUIRED_ANSWERABILITIES = frozenset({"answerable", "unanswerable", "ambiguous", "conflicting"})


def _repo_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return current.parents[2]


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _span_covered(target: dict[str, Any], candidates: list[dict[str, Any]]) -> bool:
    """Return True if the union of matching candidate spans covers target [char_start, char_end)."""
    t_ds = target["dataset_id"]
    t_sid = target["source_id"]
    t_vid = target["version_id"]
    t_start = int(target["char_start"])
    t_end = int(target["char_end"])

    matching = [
        (int(c["char_start"]), int(c["char_end"]))
        for c in candidates
        if c["dataset_id"] == t_ds
        and c["source_id"] == t_sid
        and c["version_id"] == t_vid
        and int(c["char_end"]) > t_start
        and int(c["char_start"]) < t_end
    ]
    for m_start, m_end in _merge_intervals(matching):
        if m_start <= t_start and m_end >= t_end:
            return True
    return False


def _fact_covered(fact: dict[str, Any], candidates: list[dict[str, Any]]) -> bool:
    """Return True if primary span OR any alternative span is covered by candidates."""
    if _span_covered(fact["primary"], candidates):
        return True
    return any(_span_covered(alt, candidates) for alt in fact.get("alternatives", []))


def validate_annotations(
    questions: list[dict[str, Any]],
    *,
    corpus_root: Path | None = None,
) -> list[str]:
    """Validate FR-07.1 annotation invariants and optional fixture span fidelity."""
    errors: list[str] = []
    seen_qids: set[str] = set()

    for q in questions:
        qid = q.get("question_id")
        if not isinstance(qid, str) or not qid.strip():
            errors.append("Missing or blank question_id.")
            continue
        if qid in seen_qids:
            errors.append(f"{qid}: duplicate question_id.")
        seen_qids.add(qid)

        answerability = q.get("answerability")
        if answerability not in REQUIRED_ANSWERABILITIES:
            errors.append(f"{qid}: invalid answerability '{answerability}'.")
        if not q.get("category"):
            errors.append(f"{qid}: missing category.")

        facts = q.get("required_facts", [])
        if answerability == "answerable" and not facts:
            errors.append(f"{qid}: answerable question must declare at least one required_fact.")

        seen_fids: set[str] = set()
        for fact in facts:
            fid = fact.get("fact_id")
            if not isinstance(fid, str) or not fid.strip():
                errors.append(f"{qid}: missing fact_id.")
                continue
            if fid in seen_fids:
                errors.append(f"{qid}/{fid}: duplicate fact_id.")
            seen_fids.add(fid)
            spans = [fact.get("primary", {}), *fact.get("alternatives", [])]
            for idx, span in enumerate(spans):
                if any(
                    not isinstance(span.get(key), str) or not span[key].strip()
                    for key in ("dataset_id", "source_id", "version_id", "quote")
                ) or span["dataset_id"] != q.get("dataset_id"):
                    errors.append(f"{qid}/{fid}[{idx}]: invalid evidence reference.")
                    continue
                start = span.get("char_start")
                end = span.get("char_end")
                if (
                    not isinstance(start, int)
                    or not isinstance(end, int)
                    or start < 0
                    or start >= end
                ):
                    errors.append(f"{qid}/{fid}[{idx}]: invalid half-open span [{start}, {end}).")
                    continue
                if corpus_root is not None:
                    file_path = corpus_root / span["dataset_id"] / span["source_id"]
                    if not file_path.resolve().is_relative_to(corpus_root.resolve()):
                        errors.append(f"{qid}/{fid}[{idx}]: path outside fixture corpus.")
                        continue
                    if not file_path.is_file():
                        errors.append(f"{qid}/{fid}[{idx}]: fixture file not found: {file_path}.")
                        continue
                    text = file_path.read_text(encoding="utf-8").replace("\r\n", "\n")
                    extracted = text[start:end]
                    if end > len(text) or extracted != span["quote"]:
                        errors.append(f"{qid}/{fid}[{idx}]: quote mismatch at [{start}, {end}).")
    return errors


def _first_rank_fact_complete(
    fact: dict[str, Any],
    ranked_candidates: list[dict[str, Any]],
) -> int | None:
    """Return 1-based rank where fact first becomes complete (supporting cross-chunk union)."""
    ordered = sorted(ranked_candidates, key=lambda c: int(c["rank"]))
    prefix: list[dict[str, Any]] = []
    for cand in ordered:
        prefix.append(cand)
        if _fact_covered(fact, prefix):
            return int(cand["rank"])
    return None


def _diagnose_fact(
    fact: dict[str, Any],
    stage_spans: dict[str, list[dict[str, Any]]],
    ranked_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    in_parsed = _fact_covered(fact, stage_spans.get("parsed", []))
    in_normalized = in_parsed and _fact_covered(fact, stage_spans.get("normalized", []))
    in_indexed = in_normalized and _fact_covered(fact, stage_spans.get("indexed", []))
    rank_complete = _first_rank_fact_complete(fact, ranked_candidates) if in_indexed else None

    if not in_parsed:
        first_loss = "parsing"
        action = "inspect_parser_and_extraction"
    elif not in_normalized:
        first_loss = "normalization"
        action = "inspect_normalization_rules"
    elif not in_indexed:
        first_loss = "chunking_or_indexing"
        action = "inspect_chunking_and_index_manifest"
    elif rank_complete is None:
        first_loss = "not_in_retrieved_candidates"
        action = "inspect_retrieval_recall_and_query_terms"
    elif rank_complete > 10:
        first_loss = "retrieval_rank_11_to_20" if rank_complete <= 20 else "retrieval_below_rank_20"
        action = "inspect_ranking_or_reranker"
    else:
        first_loss = None
        action = "none"

    return {
        "fact_id": fact["fact_id"],
        "in_parsed": in_parsed,
        "in_normalized": in_normalized,
        "in_indexed": in_indexed,
        "rank_when_first_complete": rank_complete,
        "found_in_top_5": rank_complete is not None and rank_complete <= 5,
        "found_in_top_10": rank_complete is not None and rank_complete <= 10,
        "first_loss_stage": first_loss,
        "recommended_action": action,
    }


def _safe_ratio(numerator: float, denominator: int) -> dict[str, Any]:
    if denominator == 0:
        return {
            "value": None,
            "numerator": numerator,
            "denominator": 0,
            "status": "not_evaluable",
        }
    return {
        "value": round(numerator / denominator, 6),
        "numerator": numerator,
        "denominator": denominator,
        "status": "evaluated",
    }


def evaluate_run(
    run_spec: dict[str, Any],
    questions_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    stage_spans = run_spec["stage_spans"]
    retrieval_map = run_spec["retrieval_results"]

    per_question: list[dict[str, Any]] = []
    unanswerable_items: list[dict[str, Any]] = []

    total_facts = 0
    parsed_facts = 0
    normalized_facts = 0
    indexed_facts = 0

    for qid in run_spec["question_ids"]:
        q = questions_by_id[qid]
        if q["answerability"] != "answerable":
            unanswerable_items.append(
                {
                    "question_id": qid,
                    "category": q["category"],
                    "answerability": q["answerability"],
                    "unanswerable_reason": q.get("unanswerable_reason"),
                    "retrieved_candidate_count": len(retrieval_map.get(qid, [])),
                }
            )
            continue

        candidates = retrieval_map.get(qid, [])
        fact_diags = [_diagnose_fact(fact, stage_spans, candidates) for fact in q["required_facts"]]
        n_facts = len(fact_diags)
        total_facts += n_facts
        parsed_facts += sum(1 for d in fact_diags if d["in_parsed"])
        normalized_facts += sum(1 for d in fact_diags if d["in_normalized"])
        indexed_facts += sum(1 for d in fact_diags if d["in_indexed"])

        hits_at_5 = sum(1 for d in fact_diags if d["found_in_top_5"])
        hits_at_10 = sum(1 for d in fact_diags if d["found_in_top_10"])
        ranks_top10 = [
            d["rank_when_first_complete"]
            for d in fact_diags
            if d["rank_when_first_complete"] is not None and d["rank_when_first_complete"] <= 10
        ]
        rr_at_10 = (1.0 / min(ranks_top10)) if ranks_top10 else 0.0
        complete_at_10 = hits_at_10 == n_facts
        all_facts_in_index = all(d["in_indexed"] for d in fact_diags)

        per_question.append(
            {
                "question_id": qid,
                "dataset_id": q["dataset_id"],
                "category": q["category"],
                "required_fact_count": n_facts,
                "all_facts_in_index": all_facts_in_index,
                "recall_at_5": round(hits_at_5 / n_facts, 6),
                "recall_at_10": round(hits_at_10 / n_facts, 6),
                "rr_at_10": round(rr_at_10, 6),
                "complete_evidence_at_10": complete_at_10,
                "fact_diagnostics": fact_diags,
            }
        )

    def _aggregate_subset(items: list[dict[str, Any]]) -> dict[str, Any]:
        denom = len(items)
        return {
            "recall_at_5": _safe_ratio(sum(i["recall_at_5"] for i in items), denom),
            "recall_at_10": _safe_ratio(sum(i["recall_at_10"] for i in items), denom),
            "mrr_at_10": _safe_ratio(sum(i["rr_at_10"] for i in items), denom),
            "complete_evidence_at_10": _safe_ratio(
                sum(1 for i in items if i["complete_evidence_at_10"]), denom
            ),
        }

    indexed_complete_items = [item for item in per_question if item["all_facts_in_index"]]

    return {
        "run_id": run_spec["run_id"],
        "description": run_spec["description"],
        "evidence_preservation": {
            "after_parsing": _safe_ratio(parsed_facts, total_facts),
            "after_normalization": _safe_ratio(normalized_facts, total_facts),
            "in_index": _safe_ratio(indexed_facts, total_facts),
        },
        "overall_answerable": _aggregate_subset(per_question),
        "indexed_complete_subset": _aggregate_subset(indexed_complete_items),
        "unanswerable_summary": {
            "count": len(unanswerable_items),
            "excluded_from_ranking_denominators": True,
            "items": unanswerable_items,
        },
        "per_question": per_question,
    }


def _assert_close(actual: float | None, expected: float, label: str) -> None:
    if actual is None or not math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9):
        raise AssertionError(f"{label}: expected {expected}, got {actual}")


def run_all_checks(
    annotations_path: Path,
    runs_path: Path,
    *,
    output_report: Path | None = None,
) -> dict[str, Any]:
    repo_root = _repo_root()
    ann_data = json.loads(annotations_path.read_text(encoding="utf-8"))
    runs_data = json.loads(runs_path.read_text(encoding="utf-8"))
    corpus_root = repo_root / ann_data["corpus_root"]

    # 1. Validate valid synthetic annotations + exact character span fidelity
    valid_errors = validate_annotations(ann_data["questions"], corpus_root=corpus_root)
    if valid_errors:
        raise AssertionError(f"Valid synthetic annotations failed validation: {valid_errors}")

    # 2. Verify invalid annotations are caught by FR-07.1 validator
    invalid_errors = []
    for invalid in ann_data["invalid_annotations_for_validation_check"]:
        errors = validate_annotations([invalid])
        if not errors:
            raise AssertionError(f"Accepted invalid fixture {invalid['question_id']}")
        invalid_errors.extend(errors)

    questions_by_id = {q["question_id"]: q for q in ann_data["questions"]}
    evaluated = {run["run_id"]: evaluate_run(run, questions_by_id) for run in runs_data["runs"]}

    # 3. Canonical FR-07 A/B baseline assertions
    base = evaluated["run_baseline_ab"]
    _assert_close(base["overall_answerable"]["recall_at_5"]["value"], 0.50, "baseline Recall@5")
    _assert_close(base["overall_answerable"]["recall_at_10"]["value"], 1.00, "baseline Recall@10")
    _assert_close(base["overall_answerable"]["mrr_at_10"]["value"], 0.50, "baseline MRR@10")
    _assert_close(
        base["overall_answerable"]["complete_evidence_at_10"]["value"],
        1.00,
        "baseline Complete@10",
    )
    _assert_close(
        base["evidence_preservation"]["after_parsing"]["value"],
        1.00,
        "baseline parsing preservation",
    )

    # 4. Parsing loss vs Rank-17 loss diagnosis assertions
    parse_loss = evaluated["run_parsing_loss_b"]
    rank17_loss = evaluated["run_rank17_loss_b"]

    _assert_close(
        parse_loss["overall_answerable"]["recall_at_10"]["value"],
        0.50,
        "parsing_loss Recall@10",
    )
    _assert_close(
        rank17_loss["overall_answerable"]["recall_at_10"]["value"],
        0.50,
        "rank17_loss Recall@10",
    )
    _assert_close(
        parse_loss["evidence_preservation"]["after_parsing"]["value"],
        0.50,
        "parsing_loss parsing preservation",
    )
    _assert_close(
        rank17_loss["evidence_preservation"]["after_parsing"]["value"],
        1.00,
        "rank17_loss parsing preservation",
    )

    if parse_loss["indexed_complete_subset"]["recall_at_10"]["denominator"] != 0:
        raise AssertionError("parsing_loss should have indexed_complete_subset denominator == 0")
    if rank17_loss["indexed_complete_subset"]["recall_at_10"]["denominator"] != 1:
        raise AssertionError("rank17_loss should have indexed_complete_subset denominator == 1")
    _assert_close(
        rank17_loss["indexed_complete_subset"]["recall_at_10"]["value"],
        0.50,
        "rank17_loss indexed_complete_subset Recall@10",
    )

    parse_fact_b = next(
        d for d in parse_loss["per_question"][0]["fact_diagnostics"] if d["fact_id"] == "B"
    )
    rank17_fact_b = next(
        d for d in rank17_loss["per_question"][0]["fact_diagnostics"] if d["fact_id"] == "B"
    )
    if parse_fact_b["first_loss_stage"] != "parsing":
        raise AssertionError(f"Expected parsing loss stage, got {parse_fact_b['first_loss_stage']}")
    if rank17_fact_b["first_loss_stage"] != "retrieval_rank_11_to_20":
        raise AssertionError(
            f"Expected retrieval_rank_11_to_20 loss stage, got {rank17_fact_b['first_loss_stage']}"
        )
    if rank17_fact_b["rank_when_first_complete"] != 17:
        raise AssertionError(f"Expected rank 17, got {rank17_fact_b['rank_when_first_complete']}")

    # 5. Extended checks: alternative quote + dataset isolation, cross-chunk union, unanswerable sep
    ext = evaluated["run_extended_cases"]
    ext_by_q = {item["question_id"]: item for item in ext["per_question"]}
    # Q-FR07-AB: rank 1 wrong dataset (ignored), rank 2 alt A, rank 3 B -> RR@10=0.50
    _assert_close(ext_by_q["Q-FR07-AB"]["recall_at_5"], 1.00, "extended AB Recall@5")
    _assert_close(ext_by_q["Q-FR07-AB"]["rr_at_10"], 0.50, "extended AB RR@10 (isolation + alt)")
    # Q-FR07-SPLIT: rank 2 + rank 4 union covers C -> complete at rank 4 -> RR=0.25
    _assert_close(ext_by_q["Q-FR07-SPLIT"]["recall_at_5"], 1.00, "extended SPLIT Recall@5")
    _assert_close(ext_by_q["Q-FR07-SPLIT"]["rr_at_10"], 0.25, "extended SPLIT RR@10")
    # Unanswerable questions (2) excluded from ranking denominator (4 answerable questions only)
    if ext["overall_answerable"]["recall_at_10"]["denominator"] != 4:
        raise AssertionError("extended run should have 4 answerable questions in denominator")
    if ext["unanswerable_summary"]["count"] != 2:
        raise AssertionError("extended run should track 2 unanswerable questions separately")

    report = {
        "schema_version": "1.0",
        "status": "ALL_CHECKS_PASSED",
        "annotation_version": ann_data["annotation_version"],
        "valid_annotations_checked": len(ann_data["questions"]),
        "invalid_annotations_caught": len(invalid_errors),
        "invalid_annotation_messages": invalid_errors,
        "evaluated_runs": evaluated,
    }

    if output_report is not None:
        output_report.parent.mkdir(parents=True, exist_ok=True)
        output_report.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run M0 synthetic FR-07 evaluator verification checks."
    )
    root = _repo_root()
    parser.add_argument(
        "--annotations",
        type=Path,
        default=root / "evaluation" / "fixtures" / "synthetic_annotations.json",
    )
    parser.add_argument(
        "--runs",
        type=Path,
        default=root / "evaluation" / "fixtures" / "synthetic_fr07_runs.json",
    )
    parser.add_argument(
        "--output-report",
        type=Path,
        default=root / "evaluation" / "fixtures" / "fr07_synthetic_check_report.json",
    )
    args = parser.parse_args(argv)

    report = run_all_checks(
        args.annotations,
        args.runs,
        output_report=args.output_report,
    )
    base = report["evaluated_runs"]["run_baseline_ab"]["overall_answerable"]
    parse_b = report["evaluated_runs"]["run_parsing_loss_b"]["per_question"][0]["fact_diagnostics"][
        1
    ]
    rank17_b = report["evaluated_runs"]["run_rank17_loss_b"]["per_question"][0]["fact_diagnostics"][
        1
    ]
    print(
        json.dumps(
            {
                "status": report["status"],
                "valid_annotations_checked": report["valid_annotations_checked"],
                "invalid_annotations_caught": report["invalid_annotations_caught"],
                "baseline_ab": {
                    "recall_at_5": base["recall_at_5"]["value"],
                    "recall_at_10": base["recall_at_10"]["value"],
                    "mrr_at_10": base["mrr_at_10"]["value"],
                    "complete_at_10": base["complete_evidence_at_10"]["value"],
                },
                "parsing_loss_b": {
                    "recall_at_10": report["evaluated_runs"]["run_parsing_loss_b"][
                        "overall_answerable"
                    ]["recall_at_10"]["value"],
                    "indexed_complete_denom": report["evaluated_runs"]["run_parsing_loss_b"][
                        "indexed_complete_subset"
                    ]["recall_at_10"]["denominator"],
                    "first_loss_stage": parse_b["first_loss_stage"],
                    "recommended_action": parse_b["recommended_action"],
                },
                "rank17_loss_b": {
                    "recall_at_10": report["evaluated_runs"]["run_rank17_loss_b"][
                        "overall_answerable"
                    ]["recall_at_10"]["value"],
                    "indexed_complete_denom": report["evaluated_runs"]["run_rank17_loss_b"][
                        "indexed_complete_subset"
                    ]["recall_at_10"]["denominator"],
                    "first_loss_stage": rank17_b["first_loss_stage"],
                    "rank_when_first_complete": rank17_b["rank_when_first_complete"],
                    "recommended_action": rank17_b["recommended_action"],
                },
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
