import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_review_queue import build_queue


def test_review_queue_excludes_frozen_test_split():
    rows = [
        {
            "sample_id": "train-1",
            "paper_id": "p-train",
            "split": "train",
            "adjudication_reason": "evidence_quote_not_found_in_input_excerpt",
            "dimension": "logic.argument",
        },
        {
            "sample_id": "test-1",
            "paper_id": "p-test",
            "split": "test",
            "adjudication_reason": "evidence_quote_not_found_in_input_excerpt",
        },
    ]

    queue, summary = build_queue(rows, limit_papers=300)

    assert [row["sample_id"] for row in queue] == ["train-1"]
    assert summary["test_rows_included"] == 0
