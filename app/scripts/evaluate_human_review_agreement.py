"""Compute agreement from normalized independent human-review files only."""

from __future__ import annotations

import argparse
import json
import statistics
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from sklearn.metrics import cohen_kappa_score


FIELDS = ("decision", "severity", "dimension")


def field_value(row: Mapping[str, Any], field: str) -> str:
    if field == "dimension":
        if not row.get("dimension_reviewed"):
            return ""
        return str(row.get("reviewer_dimension") or "").strip()
    return str(row.get(field) or "").strip()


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
                raise ValueError(f"{path}:{line_number}: test rows cannot be used for agreement")
            rows.append(value)
    return rows


def parse_source(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("source must use reviewer_id=path")
    reviewer_id, raw_path = value.split("=", 1)
    reviewer_id = reviewer_id.strip()
    path = Path(raw_path.strip())
    if not reviewer_id or not path:
        raise argparse.ArgumentTypeError("source must use non-empty reviewer_id=path")
    return reviewer_id, path


def pair_report(left_name: str, left_rows: Sequence[Mapping[str, Any]], right_name: str, right_rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    left = {str(row["sample_id"]): row for row in left_rows}
    right = {str(row["sample_id"]): row for row in right_rows}
    common = sorted(set(left) & set(right))
    result: Dict[str, Any] = {
        "left_reviewer": left_name,
        "right_reviewer": right_name,
        "overlap_records": len(common),
        "fields": {},
    }
    for field in FIELDS:
        usable = [
            sample_id
            for sample_id in common
            if field_value(left[sample_id], field)
            and field_value(right[sample_id], field)
        ]
        left_values = [field_value(left[sample_id], field) for sample_id in usable]
        right_values = [field_value(right[sample_id], field) for sample_id in usable]
        kappa = float(cohen_kappa_score(left_values, right_values)) if usable else None
        result["fields"][field] = {
            "usable_records": len(usable),
            "exact_agreement": (
                sum(a == b for a, b in zip(left_values, right_values)) / len(usable)
                if usable
                else None
            ),
            "cohen_kappa": kappa,
            "meets_0_85": kappa >= 0.85 if kappa is not None else None,
        }
    return result


def build_report(sources: Sequence[tuple[str, Path]]) -> Dict[str, Any]:
    reviewer_rows = {reviewer_id: read_jsonl(path) for reviewer_id, path in sources}
    indexed = {
        reviewer_id: {str(row["sample_id"]): row for row in rows}
        for reviewer_id, rows in reviewer_rows.items()
    }
    counts: Dict[str, int] = {}
    for rows in indexed.values():
        for sample_id in rows:
            counts[sample_id] = counts.get(sample_id, 0) + 1
    pair_reports = [
        pair_report(left, reviewer_rows[left], right, reviewer_rows[right])
        for left, right in combinations(sorted(reviewer_rows), 2)
    ]
    kappas = [
        field_report["cohen_kappa"]
        for pair in pair_reports
        for field_report in pair["fields"].values()
        if field_report["cohen_kappa"] is not None
    ]
    return {
        "reviewers": sorted(reviewer_rows),
        "reviewed_records_by_reviewer": {
            reviewer_id: len(rows) for reviewer_id, rows in sorted(reviewer_rows.items())
        },
        "unique_reviewed_records": len(counts),
        "single_review_records": sum(value == 1 for value in counts.values()),
        "double_review_records": sum(value == 2 for value in counts.values()),
        "pairwise": pair_reports,
        "available_pair_field_kappa_mean": statistics.mean(kappas) if kappas else None,
        "metric_scope_note": (
            "Kappa is computed only on records present in two independent human files and only for "
            "fields actually filled by both reviewers. An unchanged dimension cell is treated as the AI "
            "suggestion rather than an independent human dimension label. Single-review records are not gold."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        action="append",
        type=parse_source,
        required=True,
        help="Normalized reviewer file in the form reviewer_id=path; repeat once per file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/agreement_report.json"),
    )
    args = parser.parse_args()
    report = build_report(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
