import asyncio
import re

import pytest

from src.common.models import PrioritizedIssue
from src.dialogue_generation.dialogue_engine import DialogueEngine


class _FakeLLMClient:
    def __init__(self):
        self.messages = []

    async def chat_completion(self, *, messages, **_kwargs):
        self.messages = messages
        return {
            "choices": [{
                "message": {
                    "content": "论文选题具有应用价值。建议优先补充随机种子和重复次数，再说明统计口径，以提高实验可复现性。"
                }
            }]
        }


class _WorkflowFocusedLLMClient:
    async def chat_completion(self, *, messages, **_kwargs):
        return {
            "choices": [{
                "message": {
                    "content": "审计组已经完成审计分析，模型认为审计报告结果可靠，建议进入评审流程。"
                }
            }]
        }


def test_mentor_comment_targets_paper_and_uses_audit_issues():
    engine = DialogueEngine()
    fake_client = _FakeLLMClient()
    engine.llm_client = fake_client
    issues = [
        PrioritizedIssue(
            description="实验没有说明随机种子和重复次数",
            priority="warning",
            agents=["experiment_agent"],
            evidence="实验章节仅说明取平均值",
        )
    ]

    result = asyncio.run(
        engine.generate_dialogue(
            "软件工程",
            issues,
            paper_title="面向代码审查的质量评价研究",
            paper_content="摘要：本文研究自动代码审查。实验章节说明多次运行后取平均值。",
        )
    )

    system_prompt = fake_client.messages[0]["content"]
    user_prompt = fake_client.messages[1]["content"]
    assert "评语对象始终是论文原文" in system_prompt
    assert "面向代码审查的质量评价研究" in user_prompt
    assert "实验没有说明随机种子和重复次数" in user_prompt
    assert "不提 AI、模型、报告或审计组" in user_prompt
    assert result.conversation[0]["role"] == "mentor"
    assert "论文" in result.conversation[0]["content"]


def test_workflow_focused_llm_response_falls_back_to_paper_review():
    engine = DialogueEngine()
    engine.llm_client = _WorkflowFocusedLLMClient()
    issues = [
        PrioritizedIssue(
            description="实验数据审计组指出：实验缺少重复次数和随机种子说明，模型结果需要补充审计组证据",
            priority="warning",
            agents=["experiment_agent", "audit_group"],
            evidence="审计报告显示实验章节只报告平均值，审计结果需要复核",
        )
    ]

    result = asyncio.run(
        engine.generate_dialogue(
            "面向代码审查的质量评价研究",
            issues,
            paper_title="面向代码审查的质量评价研究",
            paper_content="摘要：本文研究自动代码审查质量评价方法。实验章节报告了平均结果。",
        )
    )

    content = result.conversation[0]["content"]
    for forbidden in ("AI 报告", "模型认为", "审计组", "审计报告", "审计结果", "审计分析", "评审流程", "检测到"):
        assert forbidden not in content
    assert "论文" in content
    assert "实验" in content
    assert "重复次数" in content
    assert "随机种子" in content


def test_valid_paper_focused_llm_response_is_preserved():
    engine = DialogueEngine()
    expected = (
        "论文的研究问题清楚，实验设计能够支撑主要结论。建议补充统计显著性说明，"
        "并在结论中明确方法的适用边界和后续研究方向。"
    )

    class _ValidLLMClient:
        async def chat_completion(self, *, messages, **_kwargs):
            return {"choices": [{"message": {"content": expected}}]}

    engine.llm_client = _ValidLLMClient()
    result = asyncio.run(
        engine.generate_dialogue(
            "软件工程研究",
            [],
            paper_title="软件工程研究",
            paper_content="摘要：本文研究软件工程方法。",
        )
    )

    assert result.conversation[0]["content"] == expected


class _TextLLMClient:
    def __init__(self, text):
        self.text = text
        self.messages = []

    async def chat_completion(self, *, messages, **_kwargs):
        self.messages = messages
        return {"choices": [{"message": {"content": self.text}}]}


def test_academic_model_terms_do_not_trigger_the_workflow_fallback():
    expected = (
        "论文围绕预训练语言模型的代码生成展开研究，采用 CODET 评估候选程序。"
        "建议核对 pass@1 为 65.8% 的实验设置，并补充重复运行的信息。"
        "\n\n术语表达需要统一，尤其应区分模型名称、方法名称与评价指标。"
    )
    engine = DialogueEngine()
    engine.llm_client = _TextLLMClient(expected)
    result = asyncio.run(engine.generate_dialogue(
        "软件工程", [], paper_title="CODET", paper_content="# CODET\n预训练语言模型与代码生成。",
    ))
    assert result.conversation[0]["content"] == expected
    prompt = engine.llm_client.messages[1]["content"]
    assert "分段" in prompt
    assert "空行" in prompt


def test_fallback_review_groups_findings_into_clean_paragraphs_without_altering_facts():
    issues = [
        PrioritizedIssue(description=description, priority="warning", agents=["EXP"])
        for description in [
            "[显著性检验] 论文声称CODET能显著提高性能，但未报告P值。；",
            "[误差报告] 论文中报告了pass@1为65.8%的均值，但未提供标准差或标准误。",
            "[图表一致性] 正文与表2的65.8%一致，整体一致性良好，未发现严重欺诈。",
            "[基准对比] 论文与AlphaCode-C对比，但未明确说明训练集和测试集的划分，可能存在数据泄露风险。",
            "[样本量与正态性检验] HumanEval有164个问题；N<30时的要求可能不适用，需核对。",
            "[Terminology_Inconsistency] 预训练语言模型相关表述中，pre-trained与pretrained混用。",
            "[Abbreviation_Definition] AlphaCode-C首次出现时未作解释。",
        ]
    ]
    content = DialogueEngine._fallback_review(
        "20261210_012405_519e7a1c",
        issues,
        "# CODET: CODE GENERATION WITH GENERATED TESTS\n作者信息。",
    )
    paragraphs = content.split("\n\n")
    assert len(paragraphs) >= 3
    assert all(len(paragraph) <= 500 for paragraph in paragraphs)
    assert "20261210_012405_519e7a1c" not in content
    assert "# CODET" not in content
    assert not re.search(r"\[(?:显著性检验|Terminology_Inconsistency|Abbreviation_Definition)\]", content)
    assert not any(mark in content for mark in ("。；", "。。", "；。", "优先处理：", "论文原文显示，#"))
    for value in ("CODET", "65.8%", "AlphaCode-C", "164", "N<30", "pre-trained", "pretrained", "预训练语言模型"):
        assert value in content
    assert "可能存在数据泄露风险" in content
    assert "整体一致性良好" not in content
    assert "严重欺诈" not in content


def test_generated_review_loses_list_labels_but_preserves_citations_and_numbers():
    engine = DialogueEngine()
    engine.llm_client = _TextLLMClient(
        "### 导师评语\n\n"
        "[显著性检验] 论文在表2报告pass@1为65.8%，建议核对实验设置。；\n\n"
        "[术语一致性] 论文中CODET与AlphaCode-C的命名需保持一致，引用[12]应保留。"
    )
    content = asyncio.run(engine.generate_dialogue(
        "软件工程", [], paper_title="CODET", paper_content="论文正文。",
    )).conversation[0]["content"]
    assert content.startswith("论文在表2")
    assert "[显著性检验]" not in content
    assert "[术语一致性]" not in content
    assert "[12]" in content
    assert "65.8%" in content
    assert "AlphaCode-C" in content
    assert "。；" not in content
    assert "\n\n" in content


def test_fallback_without_findings_does_not_invent_positive_assessment():
    text = DialogueEngine._fallback_review("20261210_012405_519e7a1c", [], None)
    assert "总体结构较为完整" not in text
    assert "已经形成基本的研究主题" not in text
    assert "20261210_012405_519e7a1c" not in text


@pytest.mark.parametrize("text", [
    "65.8%的pass@1来自CODET，实验设置仍需说明。",
    "1.2个百分点的差异需要结合不确定性核对。",
    "论文使用预训练 language\nmodels 生成代码，引用[12]中的定义应保留。",
])
def test_prose_formatting_preserves_sentence_initial_decimals_and_wrapped_terms(text):
    expected = text.replace("language\nmodels", "language models")
    assert DialogueEngine._format_review(text) == expected
