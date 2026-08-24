"""Tests for the engine used by ``audit_reflection/run.py``."""

from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = ROOT / "src" / "priority_sorting" / "review_engine.py"
CONFIG_PATH = ROOT / "member_d" / "review_decision" / "config" / "rule_config.json"


def load_engine_module():
    spec = importlib.util.spec_from_file_location("current_priority_review_engine", ENGINE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_current_engine_maps_evidence_quote_and_requires_verified_high_risk_evidence():
    module = load_engine_module()
    engine = module.ReviewDecisionEngine(config_path=str(CONFIG_PATH))

    sorted_results, review_marks = engine.process_audit_results([
        {
            "group_id": 5,
            "audit_results": [
                {
                    "result_id": "res-1",
                    "point": "实验可复现性",
                    "level": "Critical",
                    "score": 95,
                    "evidence_quote": "候选摘录",
                    "location": {"section": "4.2"},
                }
            ],
        }
    ])

    assert sorted_results[0].evidence_status == "unverified"
    assert any(mark.mark_type == "Evid_Missing" for mark in review_marks)

    sorted_results, review_marks = engine.process_audit_results([
        {
            "group_id": 5,
            "audit_results": [
                {
                    "result_id": "res-1b",
                    "point": "实验可复现性",
                    "level": "Critical",
                    "score": 95,
                    "evidence_quote": "原文连续摘录",
                }
            ],
        }
    ], paper_content="论文正文包含原文连续摘录，且上下文完整。")

    assert sorted_results[0].evidence_status == "strict"
    assert not any(mark.mark_type == "Evid_Missing" for mark in review_marks)

    sorted_results, review_marks = engine.process_audit_results([
        {
            "group_id": 5,
            "audit_results": [
                {
                    "result_id": "res-2",
                    "point": "实验可复现性",
                    "level": "Critical",
                    "score": 95,
                    "evidence_quote": "原文连续摘录",
                    "evidence_validation": {"exists": True, "method": "strict", "confidence": 0.97},
                }
            ],
        }
    ])

    assert sorted_results[0].evidence_status == "strict"
    assert not any(mark.mark_type == "Evid_Missing" for mark in review_marks)
