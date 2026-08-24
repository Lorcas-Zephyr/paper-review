import json
from pathlib import Path

import pytest

from scripts.build_adjudicated_training_dataset import build_dataset
from scripts.build_final_proxy_reference import build_proxy, load_standard
from scripts.run_adjudicated_baseline import rule_feature_text, run_experiment, structural_feature_text
from scripts.evaluate_evidence_grounding import evaluate_rows, fuzzy_quote_match, normalize
from scripts.build_evidence_review_queue import build_queue, classify_evidence


def test_proxy_adds_standard_provenance_and_rejects_test(tmp_path: Path):
    standard_path = tmp_path / "standard.json"
    standard_path.write_text(
        json.dumps(
            {
                "standard_id": "review-standard-v1",
                "adjudication_policy": {"test_split": "frozen_and_excluded"},
            }
        ),
        encoding="utf-8",
    )
    standard = load_standard(standard_path)
    row = {"sample_id": "s1", "paper_id": "p1", "split": "train", "decision": "modify"}
    proxy = build_proxy([row], standard)
    assert proxy[0]["review_standard_version"] == "review-standard-v1"
    assert proxy[0]["proxy_gold_status"] == "final_proxy_reference_only"
    assert proxy[0]["human_gold_claim_allowed"] is False

    with pytest.raises(ValueError, match="test rows are frozen"):
        build_proxy([{**row, "sample_id": "s2", "split": "test"}], standard)


def test_training_export_is_split_safe_and_weighted(tmp_path: Path):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {"paper_id": "p1", "split": "train"},
                {"paper_id": "p2", "split": "validation"},
                {"paper_id": "p3", "split": "test"},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    proxy = tmp_path / "proxy.jsonl"
    proxy.write_text(
        json.dumps(
            {
                "sample_id": "proxy-1",
                "paper_id": "p1",
                "split": "train",
                "dimension": "logic.argument",
                "issue_type": "missing_model",
                "decision": "modify",
                "severity": "major",
                "evidence_quote": "原文",
                "proxy_gold_status": "final_proxy_reference_only",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    ai = tmp_path / "ai.jsonl"
    ai.write_text(
        "\n".join(
            json.dumps(row, ensure_ascii=False)
            for row in [
                {
                    "sample_id": "ai-1",
                    "paper_id": "p2",
                    "split": "validation",
                    "dimension": "format.structure",
                    "issue_type": "bad_heading",
                    "decision": "unsure",
                    "severity": "minor",
                    "evidence": {"quote": "标题"},
                },
                {
                    "sample_id": "ai-test",
                    "paper_id": "p3",
                    "split": "test",
                    "dimension": "format.structure",
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="test rows are frozen"):
        build_dataset(
            manifest=manifest,
            proxy_path=proxy,
            ai_path=ai,
            parse_cache=tmp_path / "missing-cache",
            standard_id="review-standard-v1",
            max_chars=100,
        )

    ai.write_text(
        json.dumps(
            {
                "sample_id": "ai-1",
                "paper_id": "p2",
                "split": "validation",
                "dimension": "format.structure",
                "issue_type": "bad_heading",
                "decision": "unsure",
                "severity": "minor",
                "evidence": {"quote": "标题"},
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    outputs, summary = build_dataset(
        manifest=manifest,
        proxy_path=proxy,
        ai_path=ai,
        parse_cache=tmp_path / "missing-cache",
        standard_id="review-standard-v1",
        max_chars=100,
    )
    assert len(outputs["train"]) == 1
    assert len(outputs["validation"]) == 1
    assert summary["test_rows_included"] == 0
    assert outputs["train"][0]["label_weight"] == 0.7
    assert outputs["validation"][0]["label_weight"] == 0.2


def test_weighted_baseline_rejects_test_and_reports_fields():
    train = [
        {
            "paper_id": "p1",
            "split": "train",
            "paper_text_window": "实验缺少随机种子和重复次数",
            "target": {"dimension": "experiment.reproducibility", "decision": "modify", "severity": "major"},
            "label_source": "model_rules_adjudication",
            "label_weight": 0.7,
        },
        {
            "paper_id": "p2",
            "split": "train",
            "paper_text_window": "章节标题清晰且编号统一",
            "target": {"dimension": "format.structure", "decision": "accept", "severity": "pass"},
            "label_source": "ai_weak_supervision",
            "label_weight": 0.2,
        },
    ]
    validation = [
        {
            "paper_id": "p3",
            "split": "validation",
            "paper_text_window": "需要补充实验随机种子",
            "target": {"dimension": "experiment.reproducibility", "decision": "modify", "severity": "major"},
            "label_source": "ai_weak_supervision",
            "label_weight": 0.2,
        }
    ]
    report = run_experiment(train, validation, max_features=100)
    assert report["data_policy"].startswith("paper-level")
    assert set(report["fields"]) == {"dimension", "decision", "severity"}
    assert all(value["status"] == "measured" for value in report["fields"].values())
    with pytest.raises(ValueError, match="test rows are frozen"):
        run_experiment(train + [{**validation[0], "split": "test"}], validation, max_features=100)
    assert "RULE_HAS_REPRODUCIBILITY_DETAIL" in rule_feature_text(train[0]["paper_text_window"])
    enhanced = run_experiment(train, validation, max_features=100, use_rule_features=True)
    assert enhanced["feature_mode"] == "paper_text_plus_review_rules"
    assert "STRUCT_HAS_REPRODUCIBILITY" in structural_feature_text(train[0]["paper_text_window"])
    structural = run_experiment(train, validation, max_features=100, use_structural_features=True)
    assert structural["feature_mode"] == "paper_text_plus_structure"


def test_grounding_reports_precision_and_non_estimable_recall():
    rows = [
        {"paper_id": "p1", "split": "train", "evidence_quote": "evidence fragment"},
        {"paper_id": "p1", "split": "train", "evidence_quote": "missing fragment"},
    ]
    report = evaluate_rows(rows, {"p1": normalize("the evidence fragment is present")}, "proxy")
    assert report["grounded_records"] == 1
    assert report["grounding_precision"] == 0.5
    assert report["evidence_recall"]["status"] == "not_estimable"
    assert fuzzy_quote_match("this is a long evidence fragment with enough stable characters", "this is a long evidence fragment with enough stable characters")


def test_evidence_queue_keeps_fuzzy_candidates_pending(tmp_path: Path):
    paper_id = "p1"
    cache = tmp_path / "parse-cache"
    cache.mkdir()
    text = "这是一个足够长的证据片段，用于说明实验设置和结果，并且包含稳定的原文字符。"
    (cache / f"{paper_id}-paper.json").write_text(json.dumps({"text": text}, ensure_ascii=False), encoding="utf-8")
    rows = [{
        "sample_id": "s1",
        "paper_id": paper_id,
        "split": "train",
        "dimension": "experiment.reproducibility",
        "issue_type": "missing_seed",
        "decision": "modify",
        "severity": "major",
        "evidence_quote": text,
    }]
    queue = build_queue(rows, cache)
    assert queue[0]["evidence_status_auto"] == "strict"
    assert queue[0]["manual_status"] == "pending"
    assert queue[0]["manual_gold_status"] == "not_reviewed"
    assert classify_evidence("不存在的长证据片段" * 6, text)["status"] == "ungrounded"
