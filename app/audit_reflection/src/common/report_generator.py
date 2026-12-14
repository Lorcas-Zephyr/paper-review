"""
Markdown报告生成模块
生成符合导师审阅习惯的评审报告
"""
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging

logger = logging.getLogger(__name__)


class MarkdownReportGenerator:
    """Markdown报告生成器"""

    def __init__(self, output_dir: str = "reports"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def generate_report(
        self,
        paper_id: str,
        paper_title: str,
        result: Dict[str, Any]
    ) -> str:
        """
        生成完整的Markdown评审报告

        Args:
            paper_id: 论文ID
            paper_title: 论文标题
            result: 反思评估结果

        Returns:
            报告文件路径
        """
        # 生成报告内容
        content = self._build_report_content(paper_id, paper_title, result)

        # 保存到文件
        filename = f"review_report_{paper_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        filepath = self.output_dir / filename

        try:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)

            # 使用绝对路径，便于用户查找
            abs_path = str(filepath.absolute())
            logger.info(f"Markdown报告已生成: {abs_path}")
            return abs_path
        except Exception as e:
            logger.error(f"保存Markdown报告失败: {e}")
            raise

    def _get_metadata(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """获取metadata，兼容metadata和plugin_metadata两种字段名"""
        return result.get("metadata") or result.get("plugin_metadata", {})

    def _build_report_content(
        self,
        paper_id: str,
        paper_title: str,
        result: Dict[str, Any],
    ) -> str:
        """The public report deliberately exposes only three author-facing sections."""
        lines = ["# 论文评审报告", ""]
        lines.extend(self._build_basic_info(paper_id, paper_title, result))
        lines.extend(self._build_mentor_dialogue(result))
        lines.extend(self._build_issues_by_level(result))
        return "\n".join(lines).rstrip() + "\n"

    def _build_basic_info(
        self, paper_id: str, paper_title: str, result: Dict[str, Any]
    ) -> List[str]:
        score = result.get("final_score")
        score_text = f"{score:.1f} / 100" if isinstance(score, (int, float)) else "未提供"
        return [
            "## 一、基本信息", "",
            f"**论文编号**: {paper_id}",
            f"**论文标题**: {paper_title}",
            f"**评审日期**: {datetime.now().strftime('%Y年%m月%d日')}",
            f"**综合评分**: {score_text}", "",
        ]

    @staticmethod
    def format_download(content: str, paper_id: str = "") -> str:
        """Project saved legacy reports onto the public format without rewriting them.

        Legacy files may contain internal mechanisms and appendices. Only named
        author-facing sections are allowed through; the original review date,
        prose paragraphs and available paper issues are preserved.
        """
        text = content.replace("\r\n", "\n").replace("\r", "\n")
        sections: Dict[str, str] = {}
        headings = list(re.finditer(r"(?m)^## ([^\n]+)$", text))
        for index, match in enumerate(headings):
            name = re.sub(r"^[一二三四五六七八九十\d]+[、.．][ \t]*", "", match[1]).strip()
            end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
            sections[name] = text[match.end():end].strip()

        fields: Dict[str, str] = {}
        # Restrict basic info to explicit fields. Do not export the old verdict,
        # raw agent scores or the unrelated workflow summary.
        for label in ("论文编号", "论文标题", "评审日期", "综合评分"):
            found = re.search(r"(?m)^\*\*" + label + r"\*\*[:：][ \t]*([^\n]+)", text)
            if found:
                fields[label] = found[1].strip()
        if "综合评分" not in fields:
            found = re.search(r"(?m)^#{1,6}[ \t]+综合评分[:：][ \t]*([^\n]+)", text)
            if found:
                fields["综合评分"] = found[1].strip()
        fields.setdefault("论文编号", paper_id or "未记录")
        fields.setdefault("论文标题", "未记录")
        fields.setdefault("评审日期", "未记录")
        fields.setdefault("综合评分", "未提供")

        mentor = sections.get("导师评语", sections.get("导师指导意见", ""))
        mentor = re.sub(r"(?m)^\*\*指导教师\*\*[:：][^\n]*\n?", "", mentor)
        mentor = re.sub(r"(?m)^### 指导对话[ \t]*\n?", "", mentor)
        mentor = re.sub(r"(?m)^\*\*导师\*\*[:：][ \t]*", "", mentor)
        mentor = re.sub(r"(?m)^---+[ \t]*$", "", mentor).strip()
        mentor = mentor or "本次未生成导师评语。"

        issues = sections.get("论文问题清单", sections.get("问题详细列表", ""))
        issues = re.sub(r"(?m)^-[ \t]*\*\*检测组\*\*[:：][^\n]*\n?", "", issues)
        issues = re.sub(r"(?m)^###[ \t]+5\.[123][ \t]+", "### ", issues)
        issues = re.sub(r"(?m)^---+[ \t]*$", "", issues).strip()
        issues = issues or "本次未提供论文问题清单。"
        lines = ["# 论文评审报告", "", "## 一、基本信息", ""]
        lines.extend(f"**{label}**: {fields[label]}" for label in ("论文编号", "论文标题", "评审日期", "综合评分"))
        lines.extend(["", "## 二、导师评语", "", mentor, "", "## 三、论文问题清单", "", issues])
        return "\n".join(lines).rstrip() + "\n"

    def _build_header(
        self,
        paper_id: str,
        paper_title: str,
        result: Dict[str, Any]
    ) -> List[str]:
        """构建报告头部"""
        return [
            "# 硕士学位论文评审报告",
            "",
            "---",
            "",
            f"**论文编号**: {paper_id}",
            f"**论文标题**: {paper_title}",
            f"**评审日期**: {datetime.now().strftime('%Y年%m月%d日')}",
            f"**评审系统**: 反思评估组 v1.0",
            "",
            "---",
            ""
        ]

    def _build_executive_summary(self, result: Dict[str, Any]) -> List[str]:
        """构建执行摘要"""
        final_score = result.get("final_score", 0)
        verdict = result.get("verdict", "待定")
        critical_count = len(result.get("critical_issues", []))
        major_count = len(result.get("major_issues", []))
        minor_count = len(result.get("minor_issues", []))

        # 确定评级
        if final_score >= 90:
            grade = "优秀 (A)"
        elif final_score >= 80:
            grade = "良好 (B)"
        elif final_score >= 70:
            grade = "中等 (C)"
        elif final_score >= 60:
            grade = "及格 (D)"
        else:
            grade = "不及格 (F)"

        return [
            "## 一、执行摘要",
            "",
            f"### 综合评分: {final_score:.1f} / 100",
            f"### 评审等级: {grade}",
            "",
            f"**评审结论**: {verdict}",
            "",
            "### 问题统计",
            "",
            f"- **关键问题 (Critical)**: {critical_count} 个",
            f"- **重要问题 (Major)**: {major_count} 个",
            f"- **次要问题 (Minor)**: {minor_count} 个",
            f"- **问题总数**: {critical_count + major_count + minor_count} 个",
            "",
            "### 评审组参与情况",
            "",
            "本次评审由4个专业审计组共同完成：",
            "- 格式审计组：论文格式规范性审查",
            "- 逻辑审计组：论证逻辑严密性审查",
            "- 实验数据组：实验设计与数据分析审查",
            "- 文献真实性组：参考文献真实性核验",
            "",
            "---",
            ""
        ]

    def _build_audit_details(self, result: Dict[str, Any]) -> List[str]:
        """构建审计详情"""
        metadata = self._get_metadata(result)
        conflict_resolution = metadata.get("conflict_resolution", {})
        final_verdict = conflict_resolution.get("final_verdict", {})

        lines = [
            "## 二、各审计组评审详情",
            "",
            "### 2.1 评分分布",
            ""
        ]

        # 如果有原始平均分和调整后平均分
        original_score = final_verdict.get("original_average_score")
        adjusted_score = final_verdict.get("average_score")

        if original_score and adjusted_score:
            lines.append(f"- **原始平均分**: {original_score:.1f}")
            lines.append(f"- **调整后平均分**: {adjusted_score:.1f}")

            if abs(adjusted_score - original_score) > 0.1:
                adjustment = adjusted_score - original_score
                lines.append(f"- **分数调整**: {adjustment:+.1f} (基于证据验证结果)")
        else:
            lines.append(f"- **综合平均分**: {result.get('final_score', 0):.1f}")

        lines.extend([
            "",
            "### 2.2 审计组权重说明",
            "",
            "各审计组根据其专业重要性被赋予不同权重：",
            "- 逻辑审计组: 1.2 (最高权重)",
            "- 实验数据组: 1.1",
            "- 文献真实性组: 1.0",
            "- 格式审计组: 0.8",
            "",
            "---",
            ""
        ])

        return lines

    def _build_conflict_resolution(self, result: Dict[str, Any]) -> List[str]:
        """Keep cross-agent arbitration details out of the author-facing report."""
        return [
            "## 三、审阅意见综合",
            "",
            "跨组审阅已在系统内部完成；下方问题分级列表仅展示论文问题与修改建议。",
            "",
            "---",
            "",
        ]

    def _build_evidence_validation(self, result: Dict[str, Any]) -> List[str]:
        """构建证据验证结果"""
        metadata = self._get_metadata(result)
        conflict_resolution = metadata.get("conflict_resolution", {})
        evidence_validation = conflict_resolution.get("evidence_validation", {})
        evidence_enforcement = conflict_resolution.get("evidence_enforcement", {})

        lines = [
            "## 四、证据真实性验证（幻觉过滤）",
            "",
            "### 4.1 验证机制",
            "",
            "系统对所有审计意见中的证据引用进行真实性验证：",
            "1. **数据源**: 从paper_sections表提取论文原文",
            "2. **匹配方法**: 精确匹配 + 模糊匹配 + 语义匹配",
            "3. **过滤规则**: Warning/Critical级别问题必须包含有效证据，否则视为幻觉并剔除",
            ""
        ]

        if evidence_validation:
            valid_count = evidence_validation.get("valid_count", 0)
            invalid_count = evidence_validation.get("invalid_count", 0)
            total_quotes = evidence_validation.get("total_quotes", 0)
            validation_score = evidence_validation.get("validation_score", 0)

            lines.extend([
                "### 4.2 验证结果",
                "",
                f"- **有效证据引用**: {valid_count} 个",
                f"- **无效证据引用**: {invalid_count} 个",
                f"- **证据总数**: {total_quotes} 个",
                f"- **验证通过率**: {validation_score:.1%}",
                ""
            ])

            if invalid_count > 0:
                invalid_results = evidence_validation.get("invalid_results", [])
                lines.append("### 4.3 无效证据详情")
                lines.append("")
                lines.append("以下证据引用未能在论文原文中找到，已被系统剔除：")
                lines.append("")

                for invalid in invalid_results[:3]:  # 最多显示3个
                    agent_name = invalid.get("agent_name", "未知")
                    quote_preview = invalid.get("clean_quote", "")[:50]
                    lines.append(f"- **{agent_name}**: \"{quote_preview}...\"")

                if len(invalid_results) > 3:
                    lines.append(f"- *（还有 {len(invalid_results) - 3} 个无效引用）*")

                lines.append("")

        # 优先级引擎的结构化证据状态摘要。该摘要与旧版
        # conflict_resolution.evidence_validation 并列保留，避免把 fuzzy
        # 候选误写成已验证证据。
        evidence_status_counts = metadata.get("evidence_status_counts", {})
        if isinstance(evidence_status_counts, dict):
            ordered_statuses = (
                "strict", "loose", "fuzzy_candidate", "ungrounded", "missing", "unverified"
            )
            lines.extend([
                "### 4.4 证据定位状态",
                "",
                "运行时将每条 Finding 的证据定位状态单独记录；`fuzzy_candidate` 只表示候选命中，不能替代人工确认。",
                "",
            ])
            for status in ordered_statuses:
                if status in evidence_status_counts:
                    lines.append(f"- **{status}**: {evidence_status_counts.get(status, 0)} 条")
            review_required = metadata.get("evidence_review_required_count", 0)
            lines.extend([
                f"- **高风险证据待复核**: {review_required} 条",
                "",
            ])

        if evidence_enforcement:
            removed_count = evidence_enforcement.get("removed_count", 0)
            if removed_count > 0:
                lines.extend([
                    "### 4.5 强制证据关联",
                    "",
                    f"**剔除的无证据问题**: {removed_count} 个",
                    "",
                    "根据\"强制证据关联\"原则，所有Warning/Critical级别的问题必须包含evidence_quote。",
                    "未包含有效证据的问题已被系统自动剔除，以防止AI幻觉。",
                    ""
                ])

        lines.extend([
            "---",
            ""
        ])

        return lines

    def _build_issues_by_level(self, result: Dict[str, Any]) -> List[str]:
        """Export every paper issue, with severity and available author-facing details."""
        lines = ["## 三、论文问题清单", ""]
        number = 0
        for key, label in (
            ("critical_issues", "严重问题"),
            ("major_issues", "主要问题"),
            ("minor_issues", "次要问题"),
        ):
            issues = result.get(key) or []
            if not issues:
                continue
            lines.extend([f"### {label}", ""])
            for issue in issues:
                number += 1
                lines.extend([f"#### {number}. {issue.get('description', '')}", ""])
                for field, title in (("evidence", "依据"), ("suggestion", "修改建议")):
                    value = str(issue.get(field) or "").strip()
                    if value and not re.match(r"^(?:级别|等级|得分)[:：]", value):
                        lines.extend([f"- **{title}**: {value}", ""])
        if not number:
            lines.extend(["本次未提供论文问题清单。", ""])
        return lines

    def _build_mentor_dialogue(self, result: Dict[str, Any]) -> List[str]:
        """Keep the mentor's paragraphs, not the dialogue engine's metadata."""
        lines = ["## 二、导师评语", ""]
        dialogue = result.get("mentor_dialogue") or {}
        paragraphs = [
            str(turn.get("content") or "").strip()
            for turn in dialogue.get("conversation") or []
            if turn.get("role", "mentor") == "mentor" and str(turn.get("content") or "").strip()
        ]
        for paragraph in paragraphs or ["本次未生成导师评语。"]:
            lines.extend([paragraph, ""])
        return lines

    def _build_human_review_section(self, result: Dict[str, Any]) -> List[str]:
        """构建人工复核建议"""
        needs_review = result.get("needs_human_review", False)
        review_reason = result.get("human_review_reason")
        metadata = self._get_metadata(result)
        review_marks_count = metadata.get("review_marks_count", 0)

        lines = [
            "## 七、人工复核建议",
            ""
        ]

        if needs_review:
            lines.extend([
                f"### ⚠️ 建议人工复核",
                "",
                f"**触发原因**: {review_reason}",
                "",
                f"**复核标记数量**: {review_marks_count} 个",
                "",
                "系统检测到以下情况，建议由人工专家进行复核：",
                "- 审计组置信度低于阈值",
                "- 多个审计组意见严重冲突",
                "- 证据缺失或无效",
                "",
                "**复核建议**:",
                "1. 重点关注标记的问题点",
                "2. 核实冲突意见的准确性",
                "3. 补充缺失的证据材料",
                ""
            ])
        else:
            lines.extend([
                "### ✅ 无需人工复核",
                "",
                "系统评审结果置信度高，各审计组意见一致，无需额外人工复核。",
                ""
            ])

        lines.extend([
            "---",
            ""
        ])

        return lines

    def _build_final_recommendation(self, result: Dict[str, Any]) -> List[str]:
        """构建最终建议"""
        verdict = result.get("verdict", "待定")
        final_score = result.get("final_score", 0)

        lines = [
            "## 八、最终评审建议",
            "",
            f"### 综合评分: {final_score:.1f} / 100",
            "",
            f"### 评审结论",
            "",
            f"**{verdict}**",
            "",
            "### 具体建议",
            ""
        ]

        # 根据分数给出具体建议
        if final_score >= 85:
            lines.extend([
                "论文质量优秀，研究工作扎实，论证严密，建议：",
                "1. 直接通过答辩",
                "2. 可作为优秀论文推荐",
                "3. 建议投稿高水平期刊或会议",
                ""
            ])
        elif final_score >= 75:
            lines.extend([
                "论文质量良好，但存在一些可改进之处，建议：",
                "1. 针对指出的问题进行小修",
                "2. 完善实验数据和分析",
                "3. 修改后可通过答辩",
                ""
            ])
        elif final_score >= 60:
            lines.extend([
                "论文基本达到要求，但存在较多问题，建议：",
                "1. 认真修改所有指出的问题",
                "2. 补充必要的实验和论证",
                "3. 大修后重新提交评审",
                ""
            ])
        else:
            lines.extend([
                "论文存在严重问题，未达到硕士学位论文要求，建议：",
                "1. 全面修改论文结构和内容",
                "2. 补充大量实验和数据",
                "3. 重新进行文献调研",
                "4. 延期答辩",
                ""
            ])

        lines.extend([
            "---",
            ""
        ])

        return lines

    def _build_appendix(self, result: Dict[str, Any]) -> List[str]:
        """构建附录"""
        metadata = self._get_metadata(result)

        lines = [
            "## 附录",
            "",
            "### A. 评审系统信息",
            "",
            "- **系统名称**: 反思评估组评审系统",
            "- **系统版本**: v1.0",
            "- **LLM模型**: DeepSeek Chat",
            "- **评审日期**: " + datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            "",
            "### B. 评审流程",
            "",
            "1. 4个专业审计组独立评审",
            "2. 优先级排序和复核标记",
            "3. 冲突检测和智能裁决",
            "4. 证据真实性验证（幻觉过滤）",
            "5. 加权投票计算综合得分",
            "6. 生成导师指导意见",
            "7. 输出最终评审报告",
            "",
            "### C. 数据统计",
            ""
        ]

        sorted_results_count = metadata.get("sorted_results_count", 0)
        review_marks_count = metadata.get("review_marks_count", 0)
        conflict_resolution = metadata.get("conflict_resolution", {})
        resolved_issues_count = len(conflict_resolution.get("resolved_issues", []))

        lines.extend([
            f"- **审核项总数**: {sorted_results_count}",
            f"- **复核标记数**: {review_marks_count}",
            f"- **冲突裁决数**: {resolved_issues_count}",
            ""
        ])

        return lines

    def _build_footer(self) -> List[str]:
        """构建页脚"""
        return [
            "---",
            "",
            "*本报告由反思评估组评审系统自动生成*",
            "",
            f"*生成时间: {datetime.now().strftime('%Y年%m月%d日 %H:%M:%S')}*",
            ""
        ]


# 全局实例
report_generator = MarkdownReportGenerator()
