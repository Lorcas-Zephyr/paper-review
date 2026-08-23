import asyncio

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
