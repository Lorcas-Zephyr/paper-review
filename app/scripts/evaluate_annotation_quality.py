"""Validate AI annotations and optionally compute human inter-rater agreement."""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping

from jsonschema import Draft202012Validator, FormatChecker
from sklearn.metrics import cohen_kappa_score


BANNED_PHRASES = ("AI报告", "AI 报告", "审计组", "审计智能体", "模型检测到", "模型认为")


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            rows.append(value)
    return rows


def annotation_report(rows: Iterable[Mapping[str, Any]], schema: Mapping[str, Any]) -> Dict[str, Any]:
    rows = list(rows)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    schema_errors: List[Dict[str, Any]] = []
    banned_comment_ids: List[str] = []
    ungrounded_ids: List[str] = []
    confidences: List[float] = []
    papers: set[str] = set()
    for row in rows:
        record = {key: value for key, value in row.items() if key != "split"}
        errors = sorted(validator.iter_errors(record), key=lambda error: list(error.path))
        if errors:
            schema_errors.append(
                {
                    "sample_id": row.get("sample_id"),
                    "errors": [error.message for error in errors],
                }
            )
        comment = str(row.get("mentor_comment", ""))
        if any(phrase in comment for phrase in BANNED_PHRASES):
            banned_comment_ids.append(str(row.get("sample_id")))
        if row.get("adjudication_reason") == "evidence_quote_not_found_in_input_excerpt":
            ungrounded_ids.append(str(row.get("sample_id")))
        confidence = row.get("model_confidence")
        if isinstance(confidence, (int, float)):
            confidences.append(float(confidence))
        papers.add(str(row.get("paper_id")))
    return {
        "paper_count": len(papers),
        "record_count": len(rows),
        "schema_valid_records": len(rows) - len(schema_errors),
        "schema_error_count": len(schema_errors),
        "schema_errors": schema_errors[:100],
        "banned_mentor_comment_count": len(banned_comment_ids),
        "banned_mentor_comment_sample_ids": banned_comment_ids[:100],
        "ungrounded_evidence_count": len(ungrounded_ids),
        "ungrounded_evidence_rate": len(ungrounded_ids) / len(rows) if rows else None,
        "mean_model_confidence": statistics.mean(confidences) if confidences else None,
        "dimensions": dict(Counter(str(row.get("dimension")) for row in rows)),
        "severities": dict(Counter(str(row.get("severity")) for row in rows)),
        "decisions": dict(Counter(str(row.get("decision")) for row in rows)),
    }


def agreement_report(a_rows: Iterable[Mapping[str, Any]], b_rows: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    a = {str(row["sample_id"]): row for row in a_rows}
    b = {str(row["sample_id"]): row for row in b_rows}
    common = sorted(set(a) & set(b))
    result: Dict[str, Any] = {"matched_records": len(common)}
    for field in ("dimension", "severity", "decision"):
        left = [str(a[sample_id].get(field)) for sample_id in common]
        right = [str(b[sample_id].get(field)) for sample_id in common]
        result[f"{field}_kappa"] = float(cohen_kappa_score(left, right)) if common else None
        result[f"{field}_exact_agreement"] = (
            sum(x == y for x, y in zip(left, right)) / len(common) if common else None
        )
    kappas = [value for key, value in result.items() if key.endswith("_kappa") and value is not None]
    result["macro_kappa"] = statistics.mean(kappas) if kappas else None
    result["meets_0_85"] = result["macro_kappa"] >= 0.85 if result["macro_kappa"] is not None else None
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=Path("outputs/annotations/ai_generated.jsonl"))
    parser.add_argument("--schema", type=Path, default=Path("docs/templates/annotation-record.schema.json"))
    parser.add_argument("--reviewer-a", type=Path)
    parser.add_argument("--reviewer-b", type=Path)
    parser.add_argument("--output", type=Path, default=Path("outputs/annotations/quality_report.json"))
    args = parser.parse_args()
    if bool(args.reviewer_a) != bool(args.reviewer_b):
        raise SystemExit("--reviewer-a and --reviewer-b must be supplied together")
    rows = read_jsonl(args.annotations)
    schema = json.loads(args.schema.read_text(encoding="utf-8"))
    report: Dict[str, Any] = {
        "ai_annotation_quality": annotation_report(rows, schema),
        "human_inter_rater_agreement": None,
        "metric_scope_note": "Kappa is computed only from two independent human review files, never from AI self-agreement.",
    }
    if args.reviewer_a and args.reviewer_b:
        report["human_inter_rater_agreement"] = agreement_report(
            read_jsonl(args.reviewer_a), read_jsonl(args.reviewer_b)
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    quality = report["ai_annotation_quality"]
    return 1 if quality["schema_error_count"] or quality["banned_mentor_comment_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
