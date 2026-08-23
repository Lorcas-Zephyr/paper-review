from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_human_adjudication_queue import build_queue, classify_reviews


def source_row(sample_id: str, split: str = "train") -> dict[str, object]:
    return {
        "sample_id": sample_id,
        "paper_id": f"paper-{sample_id}",
        "split": split,
        "dimension": "logic.argument",
        "issue_type": "unsupported_claim",
        "ai_decision": "accept",
        "ai_severity": "major",
        "ai_evidence": "source evidence",
        "ai_rationale": "rationale",
        "ai_suggestion": "suggestion",
        "mentor_comment": "论文评语",
    }


def review(sample_id: str, *, decision: str = "accept", severity: str = "major", complete: bool = True) -> dict[str, object]:
    return {
        "sample_id": sample_id,
        "reviewer_id": "reviewer-a",
        "decision": decision,
        "severity": severity,
        "reviewer_dimension": "",
        "dimension_reviewed": False,
        "ai_dimension": "logic.argument",
        "evidence_quote": "quote" if complete else "",
        "core_complete": complete,
    }


def test_single_review_needs_second_reviewer() -> None:
    assert classify_reviews([review("one")]) == ("needs_second_reviewer", ["single_review"])


@pytest.mark.parametrize(
    ("field", "expected_reason"),
    [("decision", "decision_disagreement"), ("severity", "severity_disagreement")],
)
def test_disagreement_needs_adjudicator(field: str, expected_reason: str) -> None:
    first = review("same")
    second = review("same")
    second[field] = "reject" if field == "decision" else "minor"
    state, reasons = classify_reviews([first, second])
    assert state == "needs_adjudicator"
    assert expected_reason in reasons


def test_complete_agreement_is_provisional_only() -> None:
    state, reasons = classify_reviews([review("same"), review("same")])
    assert state == "provisional_agreement"
    assert reasons == []


def test_dimension_change_against_unchanged_ai_value_needs_adjudicator() -> None:
    first = review("same")
    second = {**review("same"), "reviewer_id": "reviewer-b", "reviewer_dimension": "experiment.validity", "dimension_reviewed": True}
    state, reasons = classify_reviews([first, second])
    assert state == "needs_adjudicator"
    assert reasons == ["dimension_disagreement"]


def test_incomplete_pair_needs_completion() -> None:
    state, reasons = classify_reviews([review("same", complete=False), review("same")])
    assert state == "needs_completion"
    assert reasons == ["incomplete_review"]


def test_queue_does_not_create_adjudicated_labels_or_include_test() -> None:
    rows = [source_row("single"), source_row("conflict"), source_row("agree")]
    reviews = {
        "single": [review("single")],
        "conflict": [review("conflict"), {**review("conflict"), "reviewer_id": "reviewer-b", "decision": "reject"}],
        "agree": [review("agree"), {**review("agree"), "reviewer_id": "reviewer-b"}],
    }
    actions, summary = build_queue(rows, reviews)
    assert [row["sample_id"] for row in actions] == ["conflict", "single"]
    assert summary["action_records"] == 2
    assert summary["test_rows_included"] == 0
    assert summary["gold_status"].startswith("no adjudicated labels")
    for row in actions:
        assert row["adjudicator_decision"] is None
        assert row["adjudicator_severity"] is None
        assert row["adjudicator_dimension"] is None


def test_queue_rejects_test_rows() -> None:
    with pytest.raises(ValueError, match="test rows"):
        build_queue([source_row("test-row", split="test")], {})
