"""Create a deterministic human-review queue from AI annotation records."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List


def read_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def build_queue(rows: List[Dict[str, Any]], limit_papers: int) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    candidates = [
        row for row in rows
        if row.get("split") in {"train", "validation"}
        and row.get("adjudication_reason") == "evidence_quote_not_found_in_input_excerpt"
    ]
    by_paper: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        by_paper[str(row["paper_id"])].append(row)
    ordered_ids = sorted(
        by_paper,
        key=lambda paper_id: hashlib.sha256(paper_id.encode("utf-8")).hexdigest(),
    )[: max(0, limit_papers)]
    queue: List[Dict[str, Any]] = []
    for paper_id in ordered_ids:
        for row in sorted(by_paper[paper_id], key=lambda item: str(item.get("sample_id"))):
            queue.append({
                "sample_id": row.get("sample_id"),
                "paper_id": paper_id,
                "split": row.get("split"),
                "dimension": row.get("dimension"),
                "issue_type": row.get("issue_type"),
                "ai_decision": row.get("decision"),
                "ai_severity": row.get("severity"),
                "ai_evidence": row.get("evidence"),
                "ai_rationale": row.get("rationale"),
                "ai_suggestion": row.get("suggestion"),
                "mentor_comment": row.get("mentor_comment"),
                "model_confidence": row.get("model_confidence"),
                "reviewer_a": None,
                "reviewer_b": None,
                "adjudicator": None,
                "review_status": "pending",
            })
    summary = {
        "source_records": len(rows),
        "candidate_records": len(candidates),
        "selected_papers": len(ordered_ids),
        "selected_records": len(queue),
        "split_counts": dict(Counter(str(row["split"]) for row in queue)),
        "test_rows_included": sum(row.get("split") == "test" for row in queue),
        "selection": "sha256(paper_id) ascending; train and validation only",
        "review_contract": {
            "reviewers": 2,
            "adjudicator": "third independent reviewer",
            "required_fields": ["dimension", "severity", "decision", "evidence", "mentor_comment"],
            "kappa_source": "two independent human files only",
        },
    }
    return queue, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=Path("outputs/annotations_full/ai_generated.jsonl"))
    parser.add_argument("--limit-papers", type=int, default=300)
    parser.add_argument("--output", type=Path, default=Path("outputs/annotations_full/manual_review_queue.jsonl"))
    parser.add_argument("--output-csv", type=Path, default=Path("outputs/annotations_full/manual_review_queue.csv"))
    parser.add_argument("--summary", type=Path, default=Path("outputs/annotations_full/manual_review_queue_summary.json"))
    args = parser.parse_args()
    rows = list(read_jsonl(args.annotations))
    queue, summary = build_queue(rows, args.limit_papers)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        for row in queue:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    csv_fields = [
        "sample_id", "paper_id", "split", "dimension", "issue_type",
        "ai_decision", "ai_severity", "ai_evidence_section", "ai_evidence_page",
        "ai_evidence_quote", "ai_rationale", "ai_suggestion", "mentor_comment",
        "model_confidence", "reviewer_a_decision", "reviewer_a_severity",
        "reviewer_a_evidence_quote", "reviewer_a_mentor_comment",
        "reviewer_b_decision", "reviewer_b_severity", "reviewer_b_evidence_quote",
        "reviewer_b_mentor_comment", "adjudicator_decision", "adjudicator_severity",
        "adjudicator_evidence_quote", "adjudicator_mentor_comment", "review_status",
    ]
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fields)
        writer.writeheader()
        for row in queue:
            evidence = row.get("ai_evidence") or {}
            writer.writerow({
                "sample_id": row.get("sample_id"),
                "paper_id": row.get("paper_id"),
                "split": row.get("split"),
                "dimension": row.get("dimension"),
                "issue_type": row.get("issue_type"),
                "ai_decision": row.get("ai_decision"),
                "ai_severity": row.get("ai_severity"),
                "ai_evidence_section": evidence.get("section"),
                "ai_evidence_page": evidence.get("page"),
                "ai_evidence_quote": evidence.get("quote"),
                "ai_rationale": row.get("ai_rationale"),
                "ai_suggestion": row.get("ai_suggestion"),
                "mentor_comment": row.get("mentor_comment"),
                "model_confidence": row.get("model_confidence"),
                "review_status": row.get("review_status"),
            })
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
