"""Create a reproducible model-assisted adjudication reference set.

The input is limited to records independently reviewed by exactly two people.
The resolver is deliberately conservative and deterministic: equal values are
copied, semantic conflicts use documented fallback rules, and every result
retains the original reviewer values and a machine-readable reason. The output
is not a substitute for a human/mentor gold set.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence


DECISIONS = {"accept", "modify", "reject", "unsure"}
SEVERITIES = {"critical", "major", "minor", "pass"}
SEVERITY_RANK = {"pass": 0, "minor": 1, "major": 2, "critical": 3}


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
    files = [path for path in sorted(review_dir.glob("*.jsonl")) if path.name != "human_reviews.jsonl"]
    if not files:
        raise ValueError(f"no normalized reviewer files found in {review_dir}")
    for path in files:
        for row in read_jsonl(path):
            grouped[str(row["sample_id"])].append(row)
    return grouped


def load_queue(path: Path) -> Dict[str, Dict[str, Any]]:
    rows = read_jsonl(path)
    result: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sample_id = str(row["sample_id"])
        if sample_id in result:
            raise ValueError(f"duplicate sample_id in queue: {sample_id}")
        result[sample_id] = row
    return result


def value(row: Mapping[str, Any], field: str) -> str:
    return str(row.get(field) or "").strip()


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def choose_decision(rows: Sequence[Mapping[str, Any]], ai_decision: str) -> tuple[str, str]:
    values = [value(row, "decision") for row in rows]
    if values[0] and values[0] == values[1]:
        return values[0], "reviewer_consensus"
    present = set(values) - {""}
    if not present:
        return "unsure", "missing_reviewer_decisions"
    if len(present) == 1:
        return next(iter(present)), "single_nonempty_reviewer_decision"
    if "unsure" in present:
        positive = present - {"unsure"}
        if len(positive) == 1:
            return next(iter(positive)), "one_reviewer_unsure_other_reviewer_decided"
    if present == {"accept", "modify"}:
        return "modify", "accept_modify_conservative_modify"
    if "reject" in present and present & {"accept", "modify"}:
        return "modify", "reject_positive_conflict_conservative_modify"
    if ai_decision in DECISIONS:
        return ai_decision, "unresolved_conflict_ai_decision_fallback"
    return "unsure", "unresolved_conflict_unsure_fallback"


def choose_severity(rows: Sequence[Mapping[str, Any]], final_decision: str) -> tuple[str, str]:
    values = [value(row, "severity") for row in rows]
    if values[0] and values[0] == values[1]:
        return values[0], "reviewer_consensus"
    present = {item for item in values if item in SEVERITIES}
    if final_decision == "reject":
        return "pass", "reject_decision_implies_pass"
    non_pass = present - {"pass"}
    if non_pass:
        selected = max(non_pass, key=lambda item: SEVERITY_RANK[item])
        return selected, "severity_conflict_highest_non_pass"
    if "pass" in present:
        return "pass", "only_pass_reviewer_severity"
    return "minor", "missing_severity_conservative_minor"


def choose_evidence(rows: Sequence[Mapping[str, Any]], ai_evidence: Mapping[str, Any] | None) -> tuple[str | None, str]:
    quotes = [value(row, "evidence_quote") for row in rows]
    if quotes[0] and quotes[0] == quotes[1]:
        return quotes[0], "reviewer_consensus"
    nonempty = [quote for quote in quotes if quote]
    if not nonempty:
        return None, "missing_reviewer_evidence"
    ai_quote = clean_text(str((ai_evidence or {}).get("quote") or ""))
    normalized = [(quote, clean_text(quote)) for quote in nonempty]
    if ai_quote:
        matches = [quote for quote, normalized_quote in normalized if ai_quote in normalized_quote or normalized_quote in ai_quote]
        if matches:
            return min(matches, key=len), "evidence_quote_matches_ai_evidence"
    return max(nonempty, key=len), "evidence_conflict_longest_context"


def choose_dimension(rows: Sequence[Mapping[str, Any]], ai_dimension: str) -> tuple[str, str]:
    explicit = [value(row, "reviewer_dimension") for row in rows if row.get("dimension_reviewed") and value(row, "reviewer_dimension")]
    if len(explicit) == 2 and explicit[0] == explicit[1]:
        return explicit[0], "reviewer_dimension_consensus"
    if len(explicit) == 1:
        return explicit[0], "single_explicit_reviewer_dimension"
    if len(explicit) > 1:
        return ai_dimension, "conflicting_reviewer_dimensions_ai_dimension_fallback"
    return ai_dimension, "no_independent_dimension_change_ai_dimension"


def adjudicate_record(source: Mapping[str, Any], reviewers: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if source.get("split") == "test":
        raise ValueError(f"test rows are frozen: {source.get('sample_id')}")
    if len(reviewers) != 2:
        raise ValueError(f"model adjudication requires exactly two reviewers: {source.get('sample_id')}")
    ai_decision = str(source.get("ai_decision") or "").strip()
    ai_dimension = str(source.get("dimension") or "").strip()
    decision, decision_reason = choose_decision(reviewers, ai_decision)
    severity, severity_reason = choose_severity(reviewers, decision)
    evidence, evidence_reason = choose_evidence(reviewers, source.get("ai_evidence"))
    dimension, dimension_reason = choose_dimension(reviewers, ai_dimension)
    conflict_fields = []
    for field in ("decision", "severity", "evidence_quote"):
        if value(reviewers[0], field) != value(reviewers[1], field):
            conflict_fields.append(field)
    if value(reviewers[0], "reviewer_dimension") != value(reviewers[1], "reviewer_dimension"):
        conflict_fields.append("dimension")
    return {
        "sample_id": source["sample_id"],
        "paper_id": source.get("paper_id"),
        "split": source.get("split"),
        "dimension": dimension,
        "issue_type": source.get("issue_type"),
        "decision": decision,
        "severity": severity,
        "evidence_quote": evidence,
        "mentor_comment": source.get("mentor_comment"),
        "mentor_comment_source": "ai_generated_source_queue",
        "annotation_mode": "ai_assisted",
        "review_status": "adjudicated",
        "adjudicator_id": "model-rule-adjudicator-v1",
        "adjudication_version": "1.0",
        "adjudication_reasons": {
            "decision": decision_reason,
            "severity": severity_reason,
            "evidence_quote": evidence_reason,
            "dimension": dimension_reason,
        },
        "conflict_fields": conflict_fields,
        "reviewers": [
            {
                "reviewer_id": value(row, "reviewer_id"),
                "decision": value(row, "decision"),
                "severity": value(row, "severity"),
                "evidence_quote": value(row, "evidence_quote"),
                "reviewer_dimension": value(row, "reviewer_dimension"),
            }
            for row in reviewers
        ],
        "source": "two_independent_human_reviews_plus_deterministic_model_adjudication",
        "gold_status": "model_adjudicated_not_human_gold",
    }


def build_reference(review_dir: Path, queue_path: Path) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    grouped = load_reviewers(review_dir)
    queue = load_queue(queue_path)
    records: List[Dict[str, Any]] = []
    logs: List[Dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    for sample_id in sorted(grouped):
        reviewers = grouped[sample_id]
        if len(reviewers) != 2:
            continue
        if sample_id not in queue:
            raise ValueError(f"review record not found in frozen queue: {sample_id}")
        record = adjudicate_record(queue[sample_id], reviewers)
        records.append(record)
        reason_counts.update(record["adjudication_reasons"].values())
        logs.append(
            {
                "sample_id": sample_id,
                "adjudicator_id": record["adjudicator_id"],
                "conflict_fields": record["conflict_fields"],
                "adjudication_reasons": record["adjudication_reasons"],
                "selected": {field: record[field] for field in ("dimension", "decision", "severity", "evidence_quote")},
                "source_reviewers": [value(row, "reviewer_id") for row in reviewers],
            }
        )
    summary = {
        "double_review_records": len(records),
        "model_adjudicated_records": len(records),
        "records_with_conflicts": sum(bool(record["conflict_fields"]) for record in records),
        "records_without_conflicts": sum(not record["conflict_fields"] for record in records),
        "conflict_field_counts": dict(Counter(field for record in records for field in record["conflict_fields"])),
        "reason_counts": dict(reason_counts),
        "test_rows_included": 0,
        "gold_status": "model-adjudicated reference only; not human/mentor gold",
        "adjudicator_id": "model-rule-adjudicator-v1",
        "adjudication_policy": "equal values first; semantic conflicts use conservative documented fallbacks; originals retained",
    }
    return records, logs, summary


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews-dir", type=Path, default=Path("outputs/annotations_full/human_reviews/normalized"))
    parser.add_argument("--queue", type=Path, default=Path("outputs/annotations_full/manual_review_queue.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("outputs/annotations_full/human_reviews/model_adjudicated_reference_282.jsonl"))
    parser.add_argument("--log", type=Path, default=Path("outputs/annotations_full/human_reviews/model_adjudication_log.jsonl"))
    parser.add_argument("--summary", type=Path, default=Path("outputs/annotations_full/human_reviews/model_adjudication_summary.json"))
    args = parser.parse_args()
    records, logs, summary = build_reference(args.reviews_dir, args.queue)
    write_jsonl(args.output, records)
    write_jsonl(args.log, logs)
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
