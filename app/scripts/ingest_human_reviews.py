"""Normalize uploaded human-review CSV files without treating partial review as gold."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence


REQUIRED_COLUMNS = {"sample_id", "paper_id", "split", "dimension"}
REVIEW_COLUMNS = {
    "decision": "reviewer_a_decision",
    "severity": "reviewer_a_severity",
    "evidence_quote": "reviewer_a_evidence_quote",
    "mentor_comment": "reviewer_a_mentor_comment",
}
ALLOWED_DIMENSIONS = {
    "logic.argument",
    "experiment.validity",
    "experiment.reproducibility",
    "citation.authenticity",
    "citation.relevance",
    "format.structure",
    "writing.academic",
    "overall.quality",
}
DIMENSION_CORRECTION = re.compile(
    r"^(?P<old>[a-z]+\.[a-z]+)\(error\)\s+(?P<new>[a-z]+\.[a-z]+)$"
)


def _filled(value: Any) -> bool:
    return bool(str(value or "").strip())


def read_queue_dimensions(path: Path) -> Dict[str, str]:
    """Load the frozen AI dimension column before reading reviewer edits."""
    dimensions: Dict[str, str] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            sample_id = str(row.get("sample_id") or "").strip()
            dimension = str(row.get("dimension") or "").strip()
            if not sample_id or not dimension:
                raise ValueError(f"{path}:{line_number}: sample_id and dimension are required")
            if sample_id in dimensions:
                raise ValueError(f"{path}:{line_number}: duplicate sample_id {sample_id}")
            if row.get("split") == "test":
                raise ValueError(f"{path}:{line_number}: test rows are frozen")
            dimensions[sample_id] = dimension
    return dimensions


def read_reviewer_csv(
    path: Path,
    reviewer_id: str,
    ai_dimensions: Mapping[str, str] | None = None,
) -> List[Dict[str, Any]]:
    """Read one uploaded queue export and keep only rows with human input."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = sorted(REQUIRED_COLUMNS - columns)
        missing_review = sorted(set(REVIEW_COLUMNS.values()) - columns)
        if missing or missing_review:
            detail = []
            if missing:
                detail.append(f"missing required columns: {', '.join(missing)}")
            if missing_review:
                detail.append(f"missing reviewer columns: {', '.join(missing_review)}")
            raise ValueError(f"{path}: {'; '.join(detail)}")

        rows: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for line_number, source in enumerate(reader, 2):
            sample_id = str(source.get("sample_id") or "").strip()
            if not sample_id:
                raise ValueError(f"{path}:{line_number}: sample_id is empty")
            if sample_id in seen:
                raise ValueError(f"{path}:{line_number}: duplicate sample_id {sample_id}")
            seen.add(sample_id)

            review = {
                field: str(source.get(column) or "").strip()
                for field, column in REVIEW_COLUMNS.items()
            }
            if not any(_filled(value) for value in review.values()):
                continue
            split = str(source.get("split") or "").strip()
            if split == "test":
                raise ValueError(f"{path}:{line_number}: test rows are frozen and cannot be imported")
            if split not in {"train", "validation"}:
                raise ValueError(f"{path}:{line_number}: unsupported split {split!r}")
            raw_dimension = str(source.get("dimension") or "").strip()
            if ai_dimensions is not None and sample_id not in ai_dimensions:
                raise ValueError(f"{path}:{line_number}: sample_id is not in the frozen review queue")
            ai_dimension = ai_dimensions.get(sample_id, raw_dimension) if ai_dimensions is not None else raw_dimension
            correction = DIMENSION_CORRECTION.fullmatch(raw_dimension)
            if correction and correction.group("new") in ALLOWED_DIMENSIONS:
                reviewer_dimension = correction.group("new")
                dimension_reviewed = True
            elif raw_dimension in ALLOWED_DIMENSIONS and raw_dimension != ai_dimension:
                reviewer_dimension = raw_dimension
                dimension_reviewed = True
            else:
                # An unchanged CSV value is only the AI suggestion, not an independent human label.
                reviewer_dimension = ""
                dimension_reviewed = False

            rows.append(
                {
                    "sample_id": sample_id,
                    "paper_id": str(source.get("paper_id") or "").strip(),
                    "split": split,
                    "ai_dimension": ai_dimension,
                    "reviewer_dimension_raw": raw_dimension,
                    "reviewer_dimension": reviewer_dimension,
                    "dimension_reviewed": dimension_reviewed,
                    "issue_type": str(source.get("issue_type") or "").strip(),
                    "decision": review["decision"],
                    "severity": review["severity"],
                    "evidence_quote": review["evidence_quote"],
                    "mentor_comment": review["mentor_comment"],
                    "review_status": str(source.get("review_status") or "pending").strip(),
                    "reviewer_id": reviewer_id,
                    "source_file": path.name,
                    "core_complete": bool(
                        _filled(review["decision"])
                        and _filled(review["severity"])
                        and _filled(review["evidence_quote"])
                    ),
                }
            )
    return rows


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")


def build_coverage(reviewer_rows: Mapping[str, Sequence[Mapping[str, Any]]]) -> Dict[str, Any]:
    by_reviewer = {
        reviewer: {str(row["sample_id"]): row for row in rows}
        for reviewer, rows in reviewer_rows.items()
    }
    counts = Counter(
        sample_id
        for rows in by_reviewer.values()
        for sample_id in rows
    )
    pairwise: Dict[str, Dict[str, int]] = {}
    reviewers = sorted(by_reviewer)
    for index, left in enumerate(reviewers):
        for right in reviewers[index + 1 :]:
            left_ids = set(by_reviewer[left])
            right_ids = set(by_reviewer[right])
            pairwise[f"{left}__{right}"] = {
                "overlap_records": len(left_ids & right_ids),
                "left_only_records": len(left_ids - right_ids),
                "right_only_records": len(right_ids - left_ids),
            }

    field_counts: Dict[str, Dict[str, int]] = {}
    for reviewer, indexed_rows in by_reviewer.items():
        rows = list(indexed_rows.values())
        field_counts[reviewer] = {
            field: sum(_filled(row.get(field)) for row in rows)
            for field in ("decision", "severity", "evidence_quote", "mentor_comment")
        }
        field_counts[reviewer]["dimension_reviewed"] = sum(
            bool(row.get("dimension_reviewed")) for row in rows
        )
        field_counts[reviewer]["core_complete"] = sum(
            bool(row.get("core_complete")) for row in rows
        )

    return {
        "reviewer_count": len(reviewers),
        "reviewers": reviewers,
        "reviewed_records_by_reviewer": {
            reviewer: len(rows) for reviewer, rows in sorted(by_reviewer.items())
        },
        "unique_reviewed_records": len(counts),
        "single_review_records": sum(value == 1 for value in counts.values()),
        "double_review_records": sum(value == 2 for value in counts.values()),
        "records_reviewed_by_three_or_more": sum(value >= 3 for value in counts.values()),
        "pairwise_overlap": pairwise,
        "field_completion_by_reviewer": field_counts,
        "test_rows_included": 0,
        "kappa_scope_note": (
            "Only records reviewed independently by the same two reviewers are eligible for Kappa; "
            "single-review records remain usable for coverage and adjudication queues but are not used "
            "to claim inter-rater agreement."
        ),
    }


def ingest(
    sources: Sequence[tuple[Path, str]],
    output_dir: Path,
    ai_dimensions: Mapping[str, str] | None = None,
) -> Dict[str, Any]:
    normalized_dir = output_dir / "normalized"
    reviewer_rows: Dict[str, List[Dict[str, Any]]] = {}
    for path, reviewer_id in sources:
        if reviewer_id in reviewer_rows:
            raise ValueError(f"duplicate reviewer_id: {reviewer_id}")
        rows = read_reviewer_csv(path, reviewer_id, ai_dimensions)
        reviewer_rows[reviewer_id] = rows
        write_jsonl(normalized_dir / f"{reviewer_id}.jsonl", rows)

    coverage = build_coverage(reviewer_rows)
    coverage["source_files"] = [
        {"reviewer_id": reviewer_id, "file": path.name, "record_count": len(reviewer_rows[reviewer_id])}
        for path, reviewer_id in sources
    ]
    coverage["queue_record_count"] = len(ai_dimensions) if ai_dimensions is not None else None
    coverage_path = output_dir / "review_coverage.json"
    coverage_path.parent.mkdir(parents=True, exist_ok=True)
    coverage_path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    merged = [row for rows in reviewer_rows.values() for row in rows]
    write_jsonl(output_dir / "human_reviews.jsonl", merged)
    return coverage


def parse_source(value: str) -> tuple[Path, str]:
    """Parse ``reviewer_id=path`` so names are explicit and reproducible."""
    if "=" not in value:
        raise argparse.ArgumentTypeError("source must use reviewer_id=path")
    reviewer_id, raw_path = value.split("=", 1)
    reviewer_id = reviewer_id.strip()
    path = Path(raw_path.strip())
    if not reviewer_id or not path:
        raise argparse.ArgumentTypeError("source must use non-empty reviewer_id=path")
    return path, reviewer_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        action="append",
        type=parse_source,
        required=True,
        help="Reviewer source in the form reviewer_id=path; repeat once per CSV.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews"),
    )
    parser.add_argument(
        "--queue",
        type=Path,
        default=Path("outputs/annotations_full/manual_review_queue.jsonl"),
        help="Frozen queue used to preserve the original AI dimension column.",
    )
    args = parser.parse_args()
    coverage = ingest(args.source, args.output_dir, read_queue_dimensions(args.queue))
    print(json.dumps(coverage, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
