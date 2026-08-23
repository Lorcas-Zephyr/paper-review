from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from build_dataset_card import build_card


def test_dataset_card_includes_human_review_snapshot(tmp_path: Path) -> None:
    annotation_root = tmp_path / "annotations"
    (annotation_root / "papers").mkdir(parents=True)
    (annotation_root / "errors").mkdir(parents=True)
    human_root = annotation_root / "human_reviews"
    human_root.mkdir(parents=True)
    (human_root / "review_coverage.json").write_text(
        json.dumps({"double_review_records": 282, "single_review_records": 282}), encoding="utf-8"
    )
    (human_root / "provisional_human_gold_summary.json").write_text(
        json.dumps({"double_review_records": 282, "consensus_candidate_records": 45, "needs_adjudication_records": 237}),
        encoding="utf-8",
    )
    (human_root / "adjudication_queue_summary.json").write_text(
        json.dumps({"action_records": 448, "test_rows_included": 0}), encoding="utf-8"
    )
    result = build_card(
        [{"paper_id": "p1", "split": "train", "paper_path": "p1.pdf", "paper_sha256": "x"}],
        tmp_path / "manifest.csv",
        tmp_path / "data_card.md",
        annotation_root,
    )
    assert result["human_review"]["double_review_records"] == 282
    assert result["human_review"]["provisional_consensus_records"] == 45
    assert "结题门槛=282 条双人记录" in (tmp_path / "data_card.md").read_text(encoding="utf-8")
