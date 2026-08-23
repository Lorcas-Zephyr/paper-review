"""Build an action queue from human reviews without inventing adjudicated labels."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            if value.get("split") == "test":
                raise ValueError(f"{path}:{line_number}: test rows are frozen")
            rows.append(value)
    return rows


def load_reviews(review_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    by_sample: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    files = sorted(review_dir.glob("*.jsonl"))
    if not files:
        raise ValueError(f"no normalized reviewer files found in {review_dir}")
    for path in files:
        if path.name == "human_reviews.jsonl":
            continue
        for row in read_jsonl(path):
            by_sample[str(row["sample_id"])].append(row)
    return by_sample


def classify_reviews(rows: List[Mapping[str, Any]]) -> tuple[str, List[str]]:
    if len(rows) < 2:
        return "needs_second_reviewer", ["single_review"]

    reasons: List[str] = []
    for field in ("decision", "severity"):
        values = {str(row.get(field) or "").strip() for row in rows if str(row.get(field) or "").strip()}
        if len(values) > 1:
            reasons.append(f"{field}_disagreement")
    # An unchanged cell is not an independent human label, but it is still
    # the AI dimension against which an explicit reviewer correction must be
    # compared. This catches one-reviewer-corrected/one-reviewer-unchanged.
    dimension_values = []
    has_dimension_review = False
    for row in rows:
        ai_dimension = str(row.get("ai_dimension") or row.get("dimension") or "").strip()
        if row.get("dimension_reviewed"):
            has_dimension_review = True
            value = str(row.get("reviewer_dimension") or "").strip()
        else:
            value = ai_dimension
        if value:
            dimension_values.append(value)
    if has_dimension_review and len(set(dimension_values)) > 1:
        reasons.append("dimension_disagreement")
    if any(not bool(row.get("core_complete")) for row in rows):
        reasons.append("incomplete_review")

    if any(reason.endswith("_disagreement") for reason in reasons):
        return "needs_adjudicator", reasons
    if reasons:
        return "needs_completion", reasons
    return "provisional_agreement", []


def build_queue(queue_rows: Iterable[Mapping[str, Any]], reviews: Mapping[str, List[Mapping[str, Any]]]) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    actions: List[Dict[str, Any]] = []
    state_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    queue_by_sample: Dict[str, Mapping[str, Any]] = {}
    for row in queue_rows:
        if row.get("split") == "test":
            raise ValueError(f"test rows are frozen: {row.get('sample_id')}")
        sample_id = str(row["sample_id"])
        if sample_id in queue_by_sample:
            raise ValueError(f"duplicate sample_id in frozen queue: {sample_id}")
        queue_by_sample[sample_id] = row

    unknown_review_ids = sorted(set(reviews) - set(queue_by_sample))
    if unknown_review_ids:
        raise ValueError(f"review records not found in frozen queue: {unknown_review_ids[:5]}")

    for sample_id in sorted(queue_by_sample):
        reviewer_rows = reviews.get(sample_id, [])
        if not reviewer_rows:
            continue
        state, reasons = classify_reviews(reviewer_rows)
        state_counts[state] += 1
        reason_counts.update(reasons)
        if state == "provisional_agreement":
            continue
        source = queue_by_sample[sample_id]
        actions.append(
            {
                "sample_id": sample_id,
                "paper_id": source.get("paper_id"),
                "split": source.get("split"),
                "dimension": source.get("dimension"),
                "issue_type": source.get("issue_type"),
                "ai_decision": source.get("ai_decision"),
                "ai_severity": source.get("ai_severity"),
                "ai_evidence": source.get("ai_evidence"),
                "ai_rationale": source.get("ai_rationale"),
                "ai_suggestion": source.get("ai_suggestion"),
                "mentor_comment": source.get("mentor_comment"),
                "review_state": state,
                "reasons": reasons,
                "reviewers": [dict(row) for row in sorted(reviewer_rows, key=lambda row: str(row.get("reviewer_id")))],
                "adjudicator_decision": None,
                "adjudicator_severity": None,
                "adjudicator_dimension": None,
                "adjudicator_evidence_quote": None,
                "adjudication_reason": None,
            }
        )

    summary = {
        "source_queue_records": len(queue_by_sample),
        "reviewed_records": len(reviews),
        "action_records": len(actions),
        "state_counts": dict(state_counts),
        "reason_counts": dict(reason_counts),
        "test_rows_included": sum(row.get("split") == "test" for row in actions),
        "gold_status": "no adjudicated labels created; action queue only",
    }
    return actions, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=Path("outputs/annotations_full/manual_review_queue.jsonl"))
    parser.add_argument(
        "--reviews-dir",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/normalized"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/adjudication_queue.jsonl"),
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/adjudication_queue_summary.json"),
    )
    args = parser.parse_args()
    actions, summary = build_queue(read_jsonl(args.queue), load_reviews(args.reviews_dir))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        for row in actions:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
