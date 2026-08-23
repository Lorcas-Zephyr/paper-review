import yaml
from pathlib import Path
from typing import List, Dict, Optional
import logging

import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.common.config_c import settings
from src.common.models import MentorDialogue, PrioritizedIssue
from src.api import deepseek_client

logger = logging.getLogger(__name__)

class DialogueEngine:
    def __init__(self):
        self.llm_client = deepseek_client
        self.phrases = self._load_phrases()
        self.role_personas = settings.dialogue.field_personas

    def _load_phrases(self) -> Dict:
        path = Path("config/academic_phrases.yaml")
        if path.exists():
            with open(path) as f:
                return yaml.safe_load(f)
        return {"phrases": {"criticism": {"avoid": [], "replace": []}, "guidance": {"templates": []}}}

    def _build_mentor_persona(self, field: str, severity: str) -> str:
        """根据领域和问题严重性构建论文导师人设。"""
        base = "你是一位{experience}的{field}领域导师，指导风格：{style}"
        experience = self.role_personas.get(field, "资深")
        style = "严谨且直接" if severity == "critical" else "鼓励性引导"
        persona = base.format(experience=experience, field=field, style=style)
        persona += (
            "\n\n【评价对象】你的评语对象始终是论文原文，而不是 AI 报告、审计报告、审计组或模型输出。"
            "结构化审计问题只是帮助你定位论文缺陷的辅助线索，最终表述必须是导师直接对论文作者提出的总体评价和修改指导。"
            "\n【事实约束】分析问题或举例时，只能使用下方「论文原文摘录」和「已核验审计问题」中出现的事实、文字与数字。"
            "禁止编造文中不存在的引用编号、页码或数据；没有明确依据时使用概括表述。"
            "成文中不得出现“AI 报告认为”“审计组指出”“模型检测到”等措辞。"
        )
        return persona

    @staticmethod
    def _paper_excerpt(paper_content: Optional[str], max_chars: int = 12000) -> str:
        content = (paper_content or "").strip()
        if not content:
            return "（未提供论文正文；只能依据已核验审计问题形成概括性评语。）"
        if len(content) <= max_chars:
            return content
        head_chars = int(max_chars * 0.75)
        tail_chars = max_chars - head_chars
        return f"{content[:head_chars]}\n\n……（中间内容已省略）……\n\n{content[-tail_chars:]}"

    async def generate_dialogue(
        self,
        field: str,
        issues: List[PrioritizedIssue],
        *,
        paper_title: str = "",
        paper_content: Optional[str] = None,
    ) -> MentorDialogue:
        """整合审计问题，生成直接评价论文原文的导师评语。"""
        lines = []
        for i in issues[:8]:
            row = f"- {i.priority}: {i.description}"
            if getattr(i, "evidence", None):
                row += f"（依据/证据：{i.evidence}）"
            lines.append(row)
        issue_descriptions = "\n".join(lines) or "（未形成明确问题，请依据论文摘录给出审慎的总体评价。）"
        excerpt = self._paper_excerpt(paper_content)
        system_prompt = self._build_mentor_persona(field, issues[0].priority if issues else "minor")
        user_prompt = f"""
论文题目：{paper_title or '未命名论文'}
论文领域：{field}

论文原文摘录：
{excerpt}

已核验审计问题：
{issue_descriptions}

请整合上述问题，写一份直接面向论文作者的导师评语。要求：
1. 先评价论文的研究内容、完成度和主要优点；无原文证据的优点不要虚构。
2. 将重复或相关问题合并，说明它们如何影响论文论证、实验可信度或规范性。
3. 按优先级给出可执行的修改路径，明确先改什么、再补什么、达到什么结果。
4. 形成连贯总结，不逐条复述审计 JSON，不提 AI、模型、报告或审计组。
5. 使用中文，语气温和但专业；可以指出严重问题，但避免没有依据的绝对否定。
"""
        try:
            response = await self.llm_client.chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.7,
                max_tokens=1500
            )
            content = response["choices"][0]["message"]["content"]
            # 构建结构化对话（简化：仅返回一条长消息）
            conversation = [{"role": "mentor", "content": content}]
            # 质量自评（简单规则：长度超过100字且包含建议）
            quality = 4.5 if len(content) > 100 and "建议" in content else 3.0
            return MentorDialogue(
                role=settings.dialogue.role,
                field=field,
                conversation=conversation,
                quality_score=quality
            )
        except Exception as e:
            logger.error(f"Dialogue generation failed: {e}")
            return MentorDialogue(
                role=settings.dialogue.role,
                field=field,
                conversation=[{
                    "role": "mentor",
                    "content": "论文已完成基本研究内容，但仍需结合问题列表补强论证依据、实验说明和写作规范，并按问题优先级逐项修改。",
                }],
                quality_score=2.0
            )
