from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_provisional_human_gold import build_candidate


def row(sample_id: str, reviewer: str, *, decision: str = "accept", severity: str = "major", quote: str = "quote") -> dict[str, object]:
    return {
        "sample_id": sample_id,
        "paper_id": "paper-1",
        "split": "train",
        "ai_dimension": "logic.argument",
        "issue_type": "unsupported_claim",
        "decision": decision,
        "severity": severity,
        "evidence_quote": quote,
        "reviewer_dimension": "",
        "dimension_reviewed": False,
        "reviewer_id": reviewer,
    }


def write(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text("\n".join(json.dumps(value, ensure_ascii=False) for value in rows) + "\n", encoding="utf-8")


def test_candidate_keeps_only_double_review_and_nulls_conflicts(tmp_path: Path) -> None:
    write(tmp_path / "a.jsonl", [row("agree", "a"), row("conflict", "a")])
    write(tmp_path / "b.jsonl", [row("agree", "b"), row("conflict", "b", decision="reject", quote="other")])
    write(tmp_path / "c.jsonl", [row("single", "c")])
    rows, summary = build_candidate(tmp_path)
    assert [value["sample_id"] for value in rows] == ["agree", "conflict"]
    assert rows[0]["gold_status"] == "consensus_candidate"
    assert rows[0]["decision"] == "accept"
    assert rows[1]["gold_status"] == "needs_adjudication"
    assert rows[1]["decision"] is None
    assert rows[1]["evidence_quote"] is None
    assert summary["double_review_records"] == 2
    assert summary["consensus_candidate_records"] == 1


def test_candidate_rejects_test_rows(tmp_path: Path) -> None:
    value = row("test-1", "a")
    value["split"] = "test"
    write(tmp_path / "a.jsonl", [value])
    with pytest.raises(ValueError, match="test rows"):
        build_candidate(tmp_path)
