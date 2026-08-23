"""Build a provenance-preserving candidate set from double-reviewed records.

This export is intentionally *provisional*: it never chooses one reviewer in a
two-way tie and never promotes an AI field to an adjudicated human label. Equal
human values are copied as consensus; conflicting or incomplete values remain
null and are marked for adjudication.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence


CORE_FIELDS = ("decision", "severity", "evidence_quote")


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            if row.get("split") == "test":
                raise ValueError(f"{path}:{line_number}: test rows are frozen")
            rows.append(row)
    return rows


def load_reviewers(review_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    files = sorted(review_dir.glob("*.jsonl"))
    files = [path for path in files if path.name != "human_reviews.jsonl"]
    if not files:
        raise ValueError(f"no normalized reviewer files found in {review_dir}")
    for path in files:
        for row in read_jsonl(path):
            grouped[str(row["sample_id"])].append(row)
    return grouped


def _value(row: Mapping[str, Any], field: str) -> str:
    return str(row.get(field) or "").strip()


def _consensus(rows: Sequence[Mapping[str, Any]], field: str) -> str | None:
    values = [_value(row, field) for row in rows]
    if len(values) != 2 or not values[0] or not values[1] or values[0] != values[1]:
        return None
    return values[0]


def _dimension_consensus(rows: Sequence[Mapping[str, Any]]) -> tuple[str | None, str]:
    values: List[str] = []
    explicit = False
    for row in rows:
        if row.get("dimension_reviewed"):
            explicit = True
            value = _value(row, "reviewer_dimension")
        else:
            value = ""
        if value:
            values.append(value)
    if explicit and len(values) == 2 and values[0] == values[1]:
        return values[0], "human_consensus"
    if explicit:
        return None, "needs_adjudication"
    return None, "not_independently_labeled"


def build_candidate(review_dir: Path) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    grouped = load_reviewers(review_dir)
    candidates: List[Dict[str, Any]] = []
    for sample_id in sorted(grouped):
        reviewers = grouped[sample_id]
        if len(reviewers) != 2:
            continue
        left, right = reviewers
        dimension, dimension_source = _dimension_consensus(reviewers)
        consensus = {field: _consensus(reviewers, field) for field in CORE_FIELDS}
        core_complete = all(consensus.values())
        status = "consensus_candidate" if core_complete else "needs_adjudication"
        candidates.append(
            {
                "sample_id": sample_id,
                "paper_id": left.get("paper_id"),
                "split": left.get("split"),
                "ai_dimension": left.get("ai_dimension"),
                "issue_type": left.get("issue_type"),
                "decision": consensus["decision"],
                "severity": consensus["severity"],
                "evidence_quote": consensus["evidence_quote"],
                "reviewer_dimension": dimension,
                "dimension_source": dimension_source,
                "reviewers": sorted({_value(left, "reviewer_id"), _value(right, "reviewer_id")}),
                "reviewer_values": {
                    "decision": [_value(left, "decision"), _value(right, "decision")],
                    "severity": [_value(left, "severity"), _value(right, "severity")],
                    "evidence_quote": [_value(left, "evidence_quote"), _value(right, "evidence_quote")],
                    "reviewer_dimension": [_value(left, "reviewer_dimension"), _value(right, "reviewer_dimension")],
                },
                "gold_status": status,
                "adjudicator_id": None,
                "adjudication_reason": None,
                "source": "two_independent_human_reviews",
            }
        )

    summary = {
        "source_reviewers": sorted({reviewer for row in candidates for reviewer in row["reviewers"]}),
        "double_review_records": len(candidates),
        "consensus_candidate_records": sum(row["gold_status"] == "consensus_candidate" for row in candidates),
        "needs_adjudication_records": sum(row["gold_status"] == "needs_adjudication" for row in candidates),
        "decision_consensus_records": sum(row["decision"] is not None for row in candidates),
        "severity_consensus_records": sum(row["severity"] is not None for row in candidates),
        "evidence_consensus_records": sum(row["evidence_quote"] is not None for row in candidates),
        "dimension_human_consensus_records": sum(row["dimension_source"] == "human_consensus" for row in candidates),
        "test_rows_included": 0,
        "gold_status": "provisional candidate only; not adjudicated human gold",
    }
    return candidates, summary


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews-dir", type=Path, default=Path("outputs/annotations_full/human_reviews/normalized"))
    parser.add_argument("--output", type=Path, default=Path("outputs/annotations_full/human_reviews/provisional_human_gold_282.jsonl"))
    parser.add_argument(
        "--consensus-output",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/provisional_human_gold_consensus.jsonl"),
        help="Rows whose decision, severity, and evidence are all identical across both reviewers.",
    )
    parser.add_argument("--summary", type=Path, default=Path("outputs/annotations_full/human_reviews/provisional_human_gold_summary.json"))
    args = parser.parse_args()
    rows, summary = build_candidate(args.reviews_dir)
    write_jsonl(args.output, rows)
    write_jsonl(args.consensus_output, [row for row in rows if row["gold_status"] == "consensus_candidate"])
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
