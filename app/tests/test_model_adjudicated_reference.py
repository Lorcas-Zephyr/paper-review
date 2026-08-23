from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_model_adjudicated_reference import adjudicate_record, build_reference


def reviewer(reviewer_id: str, *, decision: str, severity: str, quote: str, dimension: str = "") -> dict[str, object]:
    return {
        "reviewer_id": reviewer_id,
        "decision": decision,
        "severity": severity,
        "evidence_quote": quote,
        "reviewer_dimension": dimension,
        "dimension_reviewed": bool(dimension),
    }


def source(sample_id: str = "s1") -> dict[str, object]:
    return {
        "sample_id": sample_id,
        "paper_id": "p1",
        "split": "train",
        "dimension": "logic.argument",
        "issue_type": "unsupported_claim",
        "ai_decision": "unsure",
        "ai_evidence": {"quote": "原文证据"},
        "mentor_comment": "论文评语",
    }


def test_model_adjudication_is_deterministic_and_keeps_provenance() -> None:
    record = adjudicate_record(
        source(),
        [
            reviewer("a", decision="accept", severity="minor", quote="原文证据"),
            reviewer("b", decision="reject", severity="pass", quote="另一段上下文"),
        ],
    )
    assert record["decision"] == "modify"
    assert record["severity"] == "minor"
    assert record["evidence_quote"] == "原文证据"
    assert record["gold_status"] == "model_adjudicated_not_human_gold"
    assert record["adjudicator_id"] == "model-rule-adjudicator-v1"
    assert record["reviewers"][0]["decision"] == "accept"


def test_build_reference_excludes_single_and_test_rows(tmp_path: Path) -> None:
    review_dir = tmp_path / "reviews"
    review_dir.mkdir()
    rows_a = [reviewer("a", decision="accept", severity="major", quote="q")]
    rows_b = [reviewer("b", decision="accept", severity="major", quote="q")]
    for rows, name in ((rows_a, "a"), (rows_b, "b")):
        payload = {"sample_id": "s1", "paper_id": "p1", "split": "train", **rows[0]}
        (review_dir / f"{name}.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")
    queue = tmp_path / "queue.jsonl"
    queue.write_text(json.dumps(source()) + "\n", encoding="utf-8")
    records, logs, summary = build_reference(review_dir, queue)
    assert len(records) == len(logs) == 1
    assert summary["model_adjudicated_records"] == 1
    assert summary["test_rows_included"] == 0


def test_adjudication_rejects_test_source() -> None:
    value = source("test-1")
    value["split"] = "test"
    with pytest.raises(ValueError, match="test rows"):
        adjudicate_record(value, [reviewer("a", decision="accept", severity="major", quote="q"), reviewer("b", decision="accept", severity="major", quote="q")])
