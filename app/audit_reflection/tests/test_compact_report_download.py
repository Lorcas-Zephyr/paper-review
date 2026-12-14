"""Public downloads contain author-facing review content, never workflow diagnostics."""
from __future__ import annotations
import importlib.util
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from src.common.report_generator import MarkdownReportGenerator

MENTOR = "论文中CODET的pass@1为65.8%，建议明确实验设置。\n\n全文术语应统一，并解释AlphaCode-C的使用范围。"
SECTIONS = ["一、基本信息", "二、导师评语", "三、论文问题清单"]


def top_sections(text):
    return re.findall(r"^## (.+)$", text, flags=re.MULTILINE)


def author_result():
    return {
        "final_score": 86.3,
        "verdict": "INTERNAL_VERDICT_SENTINEL",
        "critical_issues": [{"description": "关键问题描述", "evidence": "关键问题原文", "agents": ["审计组内部代号"]}],
        "major_issues": [{"description": "主要问题描述", "evidence": "主要问题原文", "suggestion": "核对相关实验条件。", "agents": ["审计组内部代号"]}],
        "minor_issues": [
            {"description": f"次要问题{i}：统一术语。", "evidence": f"术语原文{i}", "agents": ["审计组内部代号"]}
            for i in range(1, 8)
        ],
        "mentor_dialogue": {"role": "导师", "field": "软件工程", "conversation": [{"role": "mentor", "content": MENTOR}]},
        "needs_human_review": True,
        "human_review_reason": "INTERNAL_REVIEW_REASON_SENTINEL",
        "plugin_metadata": {
            "conflict_resolution": {"resolved_issues": [{"resolved_comment": "INTERNAL_CONFLICT_SENTINEL"}], "evidence_validation": {"validation_score": .5}},
            "evidence_status_counts": {"fuzzy_candidate": 3},
            "sorted_results_count": 100,
        },
    }


def test_generated_report_contains_exactly_the_three_requested_sections(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    result = author_result()
    path = Path(generator.generate_report("paper-123", "CODET研究", result))
    text = path.read_text(encoding="utf-8")

    assert top_sections(text) == SECTIONS
    assert "CODET研究" in text and "paper-123" in text and "86.3" in text
    assert MENTOR in text
    assert text.index("二、导师评语") < text.index("三、论文问题清单")
    for forbidden in ["INTERNAL_", "审计组内部代号", "执行摘要", "证据真实性验证", "加权投票", "人工复核建议", "最终建议", "系统版本", "附录"]:
        assert forbidden not in text
    # The private diagnostic payload is still present in the source result.
    assert result["plugin_metadata"]["sorted_results_count"] == 100


def test_downloaded_issue_list_is_complete_and_retains_available_evidence(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    text = Path(generator.generate_report("id", "论文", author_result())).read_text(encoding="utf-8")

    for i in range(1, 8):
        assert f"次要问题{i}：统一术语。" in text
        assert f"术语原文{i}" in text
    assert "关键问题原文" in text
    assert "主要问题原文" in text
    assert "核对相关实验条件。" in text
    assert "未在此展示" not in text


def test_empty_report_does_not_invent_a_positive_assessment(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    text = Path(generator.generate_report("id", "论文", {"final_score": 0})).read_text(encoding="utf-8")
    assert top_sections(text) == SECTIONS
    assert "本次未生成导师评语" in text
    assert "本次未提供论文问题清单" in text
    assert "论文质量良好" not in text
    assert "无需人工复核" not in text


LEGACY = f"""# 硕士学位论文评审报告

**论文编号**: legacy-paper
**论文标题**: 历史论文
**评审日期**: 2026年12月10日
**评审系统**: 反思评估组 v1.0

## 一、执行摘要
### 综合评分: 86.3 / 100
INTERNAL_EXECUTIVE_SUMMARY

## 二、各审计组评审详情
INTERNAL_AUDIT_DETAILS

## 三、冲突裁决与加权投票
INTERNAL_CONFLICT_NOTES

## 四、证据真实性验证（幻觉过滤）
INTERNAL_EVIDENCE_MECHANISM

## 五、问题详细列表
### 5.2 重要问题 (Major)
#### 1. 表2与正文需要核对。
- **检测组**: INTERNAL_GROUP
- **问题根源**: 表2数值65.8%，正文说明待核对。

### 5.3 次要问题 (Minor)
1. 统一pre-trained与pretrained的写法。

---

## 六、导师指导意见
**指导教师**: 导师（软件工程领域）
### 指导对话
**导师**: {MENTOR}

---

## 七、人工复核建议
INTERNAL_REVIEW_QUEUE

## 八、最终建议
INTERNAL_FINAL_RECOMMENDATION

## 附录
INTERNAL_TECHNICAL_APPENDIX
"""


@pytest.fixture
def download_api(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "main.py"
    spec = importlib.util.spec_from_file_location("compact_report_api_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.db_manager, "connect", AsyncMock())
    monkeypatch.setattr(module.db_manager, "disconnect", AsyncMock())
    return module


def test_http_download_projects_old_report_without_overwriting_the_archive(tmp_path, monkeypatch, download_api):
    saved = tmp_path / "历史评审报告.md"
    saved.write_text(LEGACY, encoding="utf-8")
    original = saved.read_bytes()
    monkeypatch.setattr(download_api.db_manager, "get_existing_verdict", AsyncMock(return_value={
        "plugin_metadata": {"markdown_report_path": str(saved)}
    }), raising=False)
    response = TestClient(download_api.app).get("/api/report/legacy-paper")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "attachment" in response.headers["content-disposition"]
    assert top_sections(response.text) == SECTIONS
    assert "2026年12月10日" in response.text
    assert "86.3" in response.text
    assert MENTOR in response.text
    assert "表2与正文需要核对。" in response.text
    assert "表2数值65.8%" in response.text
    assert "统一pre-trained与pretrained" in response.text
    assert "INTERNAL_" not in response.text
    assert "检测组" not in response.text
    assert saved.read_bytes() == original


def test_http_download_preserves_current_compact_content_and_paragraphs(tmp_path, monkeypatch, download_api):
    compact = f"# 论文评审报告\n\n## 一、基本信息\n\n**论文编号**: id\n**论文标题**: 论文\n**评审日期**: 2026年12月12日\n**综合评分**: 86.3 / 100\n\n## 二、导师评语\n\n{MENTOR}\n\n## 三、论文问题清单\n\n### 次要问题\n\n#### 1. 核对术语。\n\n- **依据**: pre-trained。\n"
    saved = tmp_path / "compact.md"
    saved.write_text(compact, encoding="utf-8")
    monkeypatch.setattr(download_api.db_manager, "get_existing_verdict", AsyncMock(return_value={
        "plugin_metadata": {"markdown_report_path": str(saved)}
    }), raising=False)
    response = TestClient(download_api.app).get("/api/report/id")
    assert response.status_code == 200
    assert response.text.replace("\r\n", "\n").strip() == compact.strip()


def test_http_report_directory_fallback_uses_the_same_compact_format(tmp_path, monkeypatch, download_api):
    monkeypatch.setattr(download_api, "__file__", str(tmp_path / "main.py"))
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    (report_dir / "review_report_legacy-paper_20261210_120000.md").write_text(LEGACY, encoding="utf-8")
    monkeypatch.setattr(download_api.db_manager, "get_existing_verdict", AsyncMock(return_value=None), raising=False)
    response = TestClient(download_api.app).get("/api/report/legacy-paper")
    assert response.status_code == 200
    assert top_sections(response.text) == SECTIONS
    assert "INTERNAL_" not in response.text


def test_missing_report_still_returns_404(tmp_path, monkeypatch, download_api):
    monkeypatch.setattr(download_api, "__file__", str(tmp_path / "main.py"))
    monkeypatch.setattr(download_api.db_manager, "get_existing_verdict", AsyncMock(return_value=None), raising=False)
    assert TestClient(download_api.app).get("/api/report/missing").status_code == 404


def test_new_saved_report_remains_unchanged_through_download_projection(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    saved = Path(generator.generate_report("id", "CODET研究", author_result())).read_text(encoding="utf-8")
    assert generator.format_download(saved, "id") == saved


def test_unknown_saved_sections_are_not_exposed_as_author_content():
    text = MarkdownReportGenerator.format_download(
        "# 旧报告\n\n## 系统运行记录\nPRIVATE_DIAGNOSTIC_DATA\n", "legacy-id"
    )
    assert top_sections(text) == SECTIONS
    assert "PRIVATE_DIAGNOSTIC_DATA" not in text
    assert "legacy-id" in text
    assert "本次未生成导师评语" in text
    assert "本次未提供论文问题清单" in text
