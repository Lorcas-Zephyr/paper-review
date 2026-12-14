"""Regression tests for paper-facing reflection output and scoring."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock
from types import SimpleNamespace
from pathlib import Path

import pytest

from run import (
    ReflectionOrchestrator,
    _extract_agent_hint_score,
    _filter_paper_facing_conflict_issues,
    _is_internal_conflict_resolution,
)


INDEPENDENT_AUDIT_RESOLUTION = (
    "文献审计组的结论仅针对引用格式，不涉及术语一致性，因此与格式审计组的发现不矛盾。"
    "格式审计组指出的术语不一致问题（如'pre-trained'与'pretrained'、'CODET'大小写、符号格式等）"
    "属于格式规范问题，应予以采纳。"
)


def test_group_level_scores_are_weighted_instead_of_finding_scores():
    groups = [
        {"group_score": 79, "group_weight": 1.0, "audit_results": [{"score": 10}]},
        {"group_score": 85, "group_weight": 1.1, "audit_results": [{"score": 20}]},
        {"group_score": 96, "group_weight": 0.8, "audit_results": [{"score": 30}]},
        {"group_score": 100, "group_weight": 1.2, "audit_results": [{"score": 40}]},
    ]

    # The four paper-level scores average to about 90.07; the low finding
    # scores above must not drag the paper score down to 25.
    assert _extract_agent_hint_score(groups) == pytest.approx(90.07, abs=0.01)


@pytest.mark.parametrize(
    "text",
    [
        "实验数据审计组与格式审计组的意见不构成实质性冲突，分别针对论文的不同方面。",
        "两组审计维度不同，并非对同一事实的矛盾判断。",
        "文献审计组的结论仅针对引用格式，不涉及术语一致性，因此与格式审计组的发现不矛盾。格式审计组指出的术语不一致问题属于格式规范问题，应予以采纳。",
        INDEPENDENT_AUDIT_RESOLUTION,
        "格式审计组的发现正确。缩写应在首次使用时定义，但此处问题较轻，属于格式规范问题。",
        "格式审计组指出的括号位置不一致属于细微格式问题，不影响引用正确性，但建议统一以提升专业性。",
        "格式审计组指出的问题属实，属于排版细节问题，建议修正以提升可读性。",
        "格式审计组指出的问题与数学符号标点问题同源，属于格式细节，建议统一修正。",
        "格式审计组指出的术语不一致属于格式问题；文献审计组的引用格式结论不覆盖此项，因此两者不矛盾。",
        "两组意见针对不同问题，不存在实质冲突，应分别处理。",
        "两者独立存在，建议分别修正。",
        "并非真正的冲突：实验规范与格式规范属于不同范围。",
    ],
)
def test_internal_conflict_explanations_are_not_paper_issues(text):
    assert _is_internal_conflict_resolution({"resolved_comment": text})


def _completion(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 12}}


def test_deepseek_filter_drops_independent_audit_resolution_but_keeps_paper_defect(monkeypatch):
    candidates = [
        {"agent1_name": "文献审计组", "agent2_name": "格式审计组", "resolved_comment": INDEPENDENT_AUDIT_RESOLUTION},
        {"agent1_name": "实验数据审计组", "agent2_name": "格式审计组", "resolved_comment": "论文表2的实验结果缺少置信区间，建议补充报告。"},
    ]
    audit_groups = [{"group_name": "格式审计组", "audit_results": [{
        "point": "术语一致性", "description": "pre-trained 与 pretrained 拼写不统一。",
        "evidence_quote": "pre-trained language models", "suggestion": "统一拼写。",
    }]}]
    deepseek_call = AsyncMock(return_value=_completion('{"paper_issue_ids":["conflict-002"]}'))
    monkeypatch.setattr("run.deepseek_client.chat_completion", deepseek_call)

    kept, audit = asyncio.run(_filter_paper_facing_conflict_issues(candidates, audit_groups))

    assert [item["resolved_comment"] for item in kept] == ["论文表2的实验结果缺少置信区间，建议补充报告。"]
    assert audit == {"status": "filtered", "candidate_count": 2, "kept_count": 1}
    sent_payload = json.loads(deepseek_call.await_args.kwargs["messages"][1]["content"])
    assert sent_payload["candidate_issues"][0]["issue_id"] == "conflict-001"
    assert sent_payload["independent_paper_audit_findings"][0]["evidence"] == "pre-trained language models"
    assert sent_payload["independent_paper_audit_findings"][0]["audit_group"] == "格式审计组"
    assert deepseek_call.await_args.kwargs["temperature"] == 0


def test_deepseek_filter_fails_closed_when_filter_call_fails(monkeypatch):
    deepseek_call = AsyncMock(side_effect=RuntimeError("temporary upstream failure"))
    monkeypatch.setattr("run.deepseek_client.chat_completion", deepseek_call)

    kept, audit = asyncio.run(_filter_paper_facing_conflict_issues(
        [{"resolved_comment": "两组审计结论不是论文问题。"}], [],
    ))

    assert kept == []
    assert audit == {"status": "failed_closed", "candidate_count": 1, "kept_count": 0}


def test_deepseek_filter_rejects_duplicate_or_unknown_issue_ids(monkeypatch):
    deepseek_call = AsyncMock(return_value=_completion('{"paper_issue_ids":["conflict-001","conflict-001","unknown"]}'))
    monkeypatch.setattr("run.deepseek_client.chat_completion", deepseek_call)

    kept, audit = asyncio.run(_filter_paper_facing_conflict_issues(
        [{"resolved_comment": "论文表2的实验结果缺少置信区间。"}], [],
    ))

    assert kept == []
    assert audit == {"status": "failed_closed", "candidate_count": 1, "kept_count": 0}


def test_deepseek_filter_runs_on_each_evaluation_even_without_conflict_candidates(monkeypatch):
    deepseek_call = AsyncMock(return_value=_completion('{"paper_issue_ids":[]}'))
    monkeypatch.setattr("run.deepseek_client.chat_completion", deepseek_call)

    kept, audit = asyncio.run(_filter_paper_facing_conflict_issues([], []))

    assert kept == []
    assert audit == {"status": "filtered", "candidate_count": 0, "kept_count": 0}
    deepseek_call.assert_awaited_once()


class _FakeReviewEngine:
    def process_audit_results(self, *_args, **_kwargs):
        return [], []


class _FakeConflictResolver:
    async def resolve_conflicts(self, _request):
        return SimpleNamespace(
            result={
                "resolved_issues": [
                    {
                        "agent1_name": "文献审计组",
                        "agent2_name": "格式审计组",
                        "conflict_type": "scope_mismatch",
                        "resolved_comment": INDEPENDENT_AUDIT_RESOLUTION,
                        "root_cause": "两个审计点属于不同范围",
                        "resolved_suggestion": "分别修正",
                        "final_level": "Warning",
                    },
                    {
                        "agent1_name": "实验数据审计组",
                        "agent2_name": "格式审计组",
                        "conflict_type": "direct_contradiction",
                        "resolved_comment": "摘要准确率与表5-1数值不一致。",
                        "root_cause": "摘要与表格报告了不同数值",
                        "resolved_suggestion": "统一并核对数据",
                        "final_level": "Warning",
                    },
                ],
                "final_verdict": {"average_score": 73.0},
                "evidence_validation": {},
                "evidence_enforcement": {},
            },
            usage={"tokens": 0, "latency_ms": 0},
        )


def test_process_paper_excludes_internal_conflict_from_issue_buckets(monkeypatch):
    # Keep this test independent of the report filesystem and dialogue/LLM.
    monkeypatch.setattr("run.report_generator.generate_report", lambda **_kwargs: "")
    monkeypatch.setattr(
        "run.deepseek_client.chat_completion",
        AsyncMock(return_value=_completion('{"paper_issue_ids":["conflict-002"]}')),
    )

    evaluator = ReflectionOrchestrator(
        mode="file",
        enable_dialogue=False,
        enable_hallucination_filter=False,
    )
    evaluator.review_engine = _FakeReviewEngine()
    evaluator.conflict_resolver = _FakeConflictResolver()

    audit_groups = [
        {
            "group_name": name,
            "group_score": score,
            "group_weight": weight,
            "audit_results": [{"score": 15, "level": "Info", "point": "概览"}],
        }
        for name, score, weight in (
            ("文献审计组", 79, 1.0),
            ("实验数据审计组", 85, 1.1),
            ("格式审计组", 96, 0.8),
            ("逻辑审计组", 100, 1.2),
        )
    ]

    result = asyncio.run(
        evaluator.process_paper(
            paper_id="paper-regression",
            audit_results=audit_groups,
            paper_content="摘要准确率为99.9%，表5-1准确率为95.2%。",
            paper_name="回归测试论文",
        )
    )

    assert result.final_score == pytest.approx(89.3, abs=0.2)
    issue_texts = [issue.description for issue in result.major_issues]
    assert issue_texts == ["摘要准确率与表5-1数值不一致。"]
    assert all("两组意见针对不同问题" not in text for text in issue_texts)
    # The full arbitration payload remains available for traceability, but is
    # not copied into the paper-facing issue buckets.
    raw_texts = [
        item.get("resolved_comment", "")
        for item in result.plugin_metadata["conflict_resolution"]["resolved_issues"]
    ]
    assert INDEPENDENT_AUDIT_RESOLUTION in raw_texts
    assert result.plugin_metadata["paper_issue_filter"]["status"] == "filtered"


class _UserReportedConflictResolver:
    async def resolve_conflicts(self, _request):
        comments = [
            "格式审计组的发现正确。缩写应在首次使用时定义，但此处问题较轻，属于格式规范问题。",
            "格式审计组指出的括号位置不一致属于细微格式问题，不影响引用正确性，但建议统一以提升专业性。",
            "格式审计组指出的问题属实，属于排版细节问题，建议修正以提升可读性。",
            "格式审计组指出的问题与数学符号标点问题同源，属于格式细节，建议统一修正。",
            "格式审计组指出的术语不一致属于格式问题；文献审计组的引用格式结论不覆盖此项，因此两者不矛盾。",
        ]
        return SimpleNamespace(
            result={
                "resolved_issues": [
                    {
                        "agent1_name": "文献审计组",
                        "agent2_name": "格式审计组",
                        "conflict_type": "scope_mismatch",
                        "resolved_comment": comment,
                        "root_cause": "依据文献审计组未检查格式细节。",
                        "resolved_suggestion": "建议修正格式。",
                        "final_level": "Warning",
                    }
                    for comment in comments
                ],
                "final_verdict": {"average_score": 80.0},
                "evidence_validation": {},
                "evidence_enforcement": {},
            },
            usage={"tokens": 0, "latency_ms": 0},
        )


def test_user_reported_conflict_rationales_never_enter_paper_issue_buckets(monkeypatch, tmp_path):
    from src.common.report_generator import MarkdownReportGenerator

    monkeypatch.setattr("run.report_generator", MarkdownReportGenerator(output_dir=tmp_path))
    monkeypatch.setattr(
        "run.deepseek_client.chat_completion",
        AsyncMock(return_value=_completion(
            '{"paper_issue_ids":["conflict-001","conflict-002","conflict-003","conflict-004","conflict-005"]}'
        )),
    )
    evaluator = ReflectionOrchestrator(
        mode="file",
        enable_dialogue=False,
        enable_hallucination_filter=False,
    )
    evaluator.review_engine = _FakeReviewEngine()
    evaluator.conflict_resolver = _UserReportedConflictResolver()
    evaluator.enable_dialogue = True
    mentor_call = AsyncMock(return_value=None)
    evaluator.dialogue_engine = SimpleNamespace(generate_dialogue=mentor_call)
    audit_groups = [
        {
            "group_name": name,
            "group_score": score,
            "group_weight": weight,
            "audit_results": [],
        }
        for name, score, weight in (
            ("文献审计组", 79, 1.0),
            ("实验数据审计组", 85, 1.1),
            ("格式审计组", 96, 0.8),
            ("逻辑审计组", 100, 1.2),
        )
    ]

    result = asyncio.run(
        evaluator.process_paper(
            paper_id="reported-conflict-rationales",
            audit_results=audit_groups,
            paper_content="测试正文。",
            rules_dict={"FMT-ABBREVIATION": {"severity": "MAJOR", "full_score": 10, "rule_name_cn": "缩写定义"}},
            paper_name="回归测试论文",
            audit_records=[{
                "audit_suggestion": "缩写 CODET 首次出现时应先给出英文全称。",
                "is_compliant": False,
                "agent_code": "FMT",
                "rule_id": "FMT-ABBREVIATION",
                "score_obtained": 5,
            }],
        )
    )

    assert result.critical_issues == []
    assert [issue.description for issue in result.major_issues] == [
        "[缩写定义] 缩写 CODET 首次出现时应先给出英文全称。"
    ]
    assert result.minor_issues == []
    assert len(result.plugin_metadata["conflict_resolution"]["resolved_issues"]) == 5
    assert result.plugin_metadata["paper_issue_filter"]["kept_count"] == 0
    assert result.plugin_metadata["conflict_penalty"] == 0
    mentor_issues = mentor_call.await_args.args[1]
    assert [issue.description for issue in mentor_issues] == [
        "[缩写定义] 缩写 CODET 首次出现时应先给出英文全称。"
    ]
    markdown = Path(result.plugin_metadata["markdown_report_path"]).read_text(encoding="utf-8")
    assert "缩写 CODET 首次出现时应先给出英文全称。" in markdown
    assert "格式审计组的发现正确" not in markdown
    assert "格式审计组指出" not in markdown
    assert "文献审计组未检查" not in markdown

@pytest.mark.parametrize(
    "text",
    [
        "缩写 CODET 首次出现时应先给出全称。",
        "数学公式中标点位置不统一，属于格式细节，建议修正。",
        "研究未说明训练集与测试集中的同源样本是否经过去重。",
        "正文混用 pre-trained 与 pretrained，请统一术语拼写。",
    ],
)
def test_direct_paper_defects_are_not_internal_resolution_commentary(text):
    assert not _is_internal_conflict_resolution({"resolved_comment": text})
