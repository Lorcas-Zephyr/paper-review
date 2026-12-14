import yaml
from pathlib import Path
from typing import List, Dict, Optional
import logging
import re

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

    @staticmethod
    def _sanitize_paper_fragment(text: str) -> str:
        """Rewrite workflow labels before placing evidence into mentor prose."""
        value = str(text or "")
        replacements = (
            ("实验数据审计组", "实验部分"),
            ("格式审计组", "格式检查"),
            ("文献审计组", "引用检查"),
            ("逻辑审计组", "论证检查"),
            ("审计组", "相关检查"),
            ("审计报告", "检查信息"),
            ("审计结果", "核验信息"),
            ("审计分析", "问题分析"),
            ("评审流程", "修改安排"),
            ("检测到", "显示"),
            ("模型认为", "论文中提出"),
        )
        for source, target in replacements:
            value = value.replace(source, target)
        return value

    @staticmethod
    def _is_paper_focused(text: str, paper_title: str, paper_content: Optional[str]) -> bool:
        """Reject process commentary that treats the audit workflow as the review object."""
        if not text or len(text.strip()) < 40:
            return False
        forbidden = (
            "AI 报告", "AI报告", "审计组", "审计报告", "审计 JSON", "审计结果",
            "审计分析", "评审流程", "模型认为", "报告认为",
        )
        if any(term in text for term in forbidden):
            return False
        anchors = ["论文", "本文", "研究", "实验", "结论", "引用", "格式", "摘要"]
        if not any(term in text for term in anchors):
            return False
        # A valid mentor review does not need to repeat the full paper title;
        # the paper/work anchors above are sufficient to distinguish it from
        # workflow commentary and avoid rejecting concise, title-free reviews.
        return True

    @staticmethod
    def _format_review(text: str) -> str:
        """Normalize prose layout without changing scientific names or values."""
        value = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        value = re.sub(r"^```[^\n]*\n|\n```$", "", value)
        value = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]*[^\n]*\n?", "", value)
        # Audit labels are presentation metadata; numeric citations such as
        # [12] and technical strings inside a sentence must remain unchanged.
        value = re.sub(r"(?m)^[ \t]*(?:[-*•][ \t]+|\d+(?:[、)]|\.(?!\d))[ \t]*)", "", value)
        value = re.sub(r"(?m)^[ \t]*\[(?:[A-Za-z_ -]+|[\u4e00-\u9fff]{2,20})\][ \t]*", "", value)
        value = re.sub(r"(?m)^[ \t]*(?:导师评语|导师评价)[：:][ \t]*", "", value)
        value = re.sub(r"[。；;]{2,}", lambda match: "。" if "。" in match[0] else "；", value)
        paragraphs = []
        for block in re.split(r"\n\s*\n", value):
            block = re.sub(r"(?<=[A-Za-z0-9])[ \t]*\n[ \t]*(?=[A-Za-z0-9])", " ", block)
            block = re.sub(r"\s*\n\s*", "", block).strip()
            if not block:
                continue
            # Split long paragraphs only at Chinese sentence boundaries,
            # never inside decimals, English abbreviations, or citations.
            sentences = re.findall(r"[^。！？]+[。！？]?[”’）]?", block)
            paragraph = ""
            for sentence in sentences:
                if paragraph and len(paragraph) + len(sentence) > 280:
                    paragraphs.append(paragraph)
                    paragraph = ""
                paragraph += sentence
            if paragraph:
                paragraphs.append(paragraph)
        return "\n\n".join(paragraphs)

    @staticmethod
    def _fallback_review(
        paper_title: str,
        issues: List[PrioritizedIssue],
        paper_content: Optional[str],
    ) -> str:
        """Provide theme-based prose when the provider cannot return a review."""
        title = paper_title.strip()
        if not title or re.fullmatch(r"[\d_a-f-]+(?:\.pdf)?", title, re.I):
            heading = re.search(r"(?m)^#{1,2}\s+(.{4,180})$", paper_content or "")
            title = heading[1].strip() if heading else ""
        opening = f"针对《{title}》，建议结合论文原文核对以下修改重点。" if title else "建议结合论文原文核对以下修改重点。"
        themes = {"实验与统计方面": [], "论证与结果呈现方面": [], "学术表达与格式方面": []}
        for issue in issues[:8]:
            raw = str(getattr(issue, "description", "") or "").strip()
            description = DialogueEngine._format_review(DialogueEngine._sanitize_paper_fragment(raw))
            if not description:
                continue
            # A positive consistency check is not a revision request. Retain
            # mixed findings that also identify an actual shortcoming.
            if (
                any(term in description for term in ("整体一致性良好", "未发现不一致", "数值一致"))
                and not re.search(r"不一致|缺少|缺乏|未提供|未说明|未明确|错误|异常|混乱", description.replace("未发现不一致", ""))
            ):
                continue
            description = re.sub(r"(?:根据|依据)(?:统计学专家)?知识库[，,：:]?", "", description)
            description = description.rstrip("。；; ") + "。"
            if re.search(r"Terminology|Abbreviation|术语|缩写|缩略|拼写|连字符|标点|格式", raw, re.I):
                theme = "学术表达与格式方面"
            elif re.search(r"显著|统计|均值|误差|标准差|标准误|正态|样本量|T-test|Wilcoxon|训练集|测试集|基准", raw, re.I):
                theme = "实验与统计方面"
            else:
                theme = "论证与结果呈现方面"
            if description not in themes[theme]:
                themes[theme].append(description)
        paragraphs = [opening]
        for theme, descriptions in themes.items():
            if descriptions:
                paragraphs.append(theme + "，" + "".join(descriptions))
        if len(paragraphs) == 1:
            return "当前信息不足以形成明确的论文修改结论。建议结合完整正文和实验材料进一步核对，确认具体问题后再提出修改要求。"
        paragraphs.append("修改时，建议先处理影响结论依据的问题，再统一术语和格式。完成后应逐项核对上述修改与原文是否一致。")
        return DialogueEngine._format_review("\n\n".join(paragraphs))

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
        display_title = paper_title or "未命名论文"
        if re.fullmatch(r"[\d_a-f-]+(?:\.pdf)?", paper_title, re.I):
            display_title = "请以论文原文标题为准，不要使用上传文件名"
        user_prompt = f"""
论文题目：{display_title}
论文领域：{field}

论文原文摘录：
{excerpt}

已核验审计问题：
{issue_descriptions}

请整合上述问题，写一份直接面向论文作者的导师评语。要求：
1. 先评价论文的研究内容、完成度和主要优点；无原文证据的优点不要虚构。
2. 将重复或相关问题合并，说明它们如何影响论文论证、实验可信度或规范性。
3. 按优先级给出可执行的修改路径，明确先改什么、再补什么、达到什么结果。
4. 形成连贯总结，不逐条复述审计 JSON，不提 AI、模型、报告或审计组的评审行为；论文研究对象中的“语言模型”、模型名称等专业术语可以正常使用。
5. 使用中文，语气温和但专业；可以指出严重问题，但避免没有依据的绝对否定。
6. 分段撰写为 3—5 个自然段，各段之间留一个空行。依次组织总体评价、实验与论证的修改重点、术语与格式、修改顺序；没有相应内容时合并，不凑段落。
7. 只输出评语正文，不写标题、编号、项目符号、[审计标签]或文件名，不复制 Markdown 标题。每段围绕一个主题，避免单段堆砌所有问题。
8. 保留数值、专名、引用与不确定性。“可能”“尚需核对”不能改成确认结论；已经说明一致或无需处理的检查结果不要列为缺陷。
9. 审计线索中的统计规则应结合适用条件审慎表述，不照搬“只要有均值就必须”“未写正态性检验就有问题”等绝对断言。只指出已有依据能支持的缺漏；条件不明时建议核对。
10. 合并重复内容，清理重复标点和“。；”“。。”，避免把知识库判断逐条粘贴成评语。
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
            content = self._format_review(response["choices"][0]["message"]["content"])
            if not self._is_paper_focused(content, paper_title, paper_content):
                logger.warning("Generated mentor review was not paper-focused; using deterministic fallback")
                content = self._fallback_review(paper_title, issues, paper_content)
            # One mentor turn can contain multiple blank-line-separated paragraphs.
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
                    "content": self._fallback_review(paper_title, issues, paper_content),
                }],
                quality_score=2.0
            )
