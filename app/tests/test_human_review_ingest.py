from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from evaluate_human_review_agreement import build_report
from ingest_human_reviews import build_coverage, read_reviewer_csv


FIELDS = [
    "sample_id",
    "paper_id",
    "split",
    "dimension",
    "reviewer_a_decision",
    "reviewer_a_severity",
    "reviewer_a_evidence_quote",
    "reviewer_a_mentor_comment",
]


def write_review_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_ingest_keeps_only_reviewed_non_test_rows(tmp_path: Path) -> None:
    path = tmp_path / "review.csv"
    write_review_csv(
        path,
        [
            {
                "sample_id": "train-1",
                "paper_id": "p1",
                "split": "train",
                "dimension": "logic.argument",
                "reviewer_a_decision": "accept",
                "reviewer_a_severity": "pass",
                "reviewer_a_evidence_quote": "quote",
                "reviewer_a_mentor_comment": "",
            },
            {
                "sample_id": "train-2",
                "paper_id": "p2",
                "split": "train",
                "dimension": "writing.academic",
                "reviewer_a_decision": "",
                "reviewer_a_severity": "",
                "reviewer_a_evidence_quote": "",
                "reviewer_a_mentor_comment": "",
            },
        ],
    )
    rows = read_reviewer_csv(path, "reviewer_a")
    assert [row["sample_id"] for row in rows] == ["train-1"]
    assert rows[0]["core_complete"] is True


def test_ingest_rejects_test_rows(tmp_path: Path) -> None:
    path = tmp_path / "review.csv"
    write_review_csv(
        path,
        [
            {
                "sample_id": "test-1",
                "paper_id": "p-test",
                "split": "test",
                "dimension": "logic.argument",
                "reviewer_a_decision": "accept",
                "reviewer_a_severity": "pass",
                "reviewer_a_evidence_quote": "quote",
                "reviewer_a_mentor_comment": "",
            }
        ],
    )
    with pytest.raises(ValueError, match="test rows"):
        read_reviewer_csv(path, "reviewer_a")


def test_coverage_and_agreement_scope_single_reviews(tmp_path: Path) -> None:
    rows_a = [
        {
            "sample_id": "r1",
            "paper_id": "p1",
            "split": "train",
            "ai_dimension": "logic.argument",
            "decision": "accept",
            "severity": "pass",
            "evidence_quote": "q",
            "mentor_comment": "",
            "core_complete": True,
        },
        {
            "sample_id": "r2",
            "paper_id": "p2",
            "split": "train",
            "decision": "reject",
            "severity": "major",
            "evidence_quote": "q",
            "mentor_comment": "",
            "core_complete": True,
        },
    ]
    rows_b = [dict(rows_a[0]), {**rows_a[1], "decision": "modify"}]
    coverage = build_coverage({"a": rows_a, "b": rows_b})
    assert coverage["unique_reviewed_records"] == 2
    assert coverage["double_review_records"] == 2

    for reviewer, rows in (("a", rows_a), ("b", rows_b)):
        path = tmp_path / f"{reviewer}.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    report = build_report(
        [("a", tmp_path / "a.jsonl"), ("b", tmp_path / "b.jsonl")]
    )
    decision = report["pairwise"][0]["fields"]["decision"]
    assert decision["usable_records"] == 2
    assert decision["meets_0_85"] is False
