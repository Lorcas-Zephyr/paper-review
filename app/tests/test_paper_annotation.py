from __future__ import annotations

from pathlib import Path

import pymupdf

from paper_annotation import (
    LocalPdfParser,
    ParsedDocument,
    compact_document,
    normalize_annotation_response,
    redact_personal_information,
)


def test_redaction_and_compaction_cover_the_document() -> None:
    text = "姓名：张三\n学号：2020123456\n邮箱 a@example.com\n电话 13800138000\n" + "甲" * 3000
    redacted, counts = redact_personal_information(text)
    assert "张三" not in redacted
    assert "2020123456" not in redacted
    assert "a@example.com" not in redacted
    assert "13800138000" not in redacted
    assert sum(counts.values()) == 4
    compacted = compact_document("HEAD" + "中" * 10000 + "TAIL", 1000)
    assert compacted.startswith("HEAD")
    assert compacted.endswith("TAIL")
    assert len(compacted) <= 1000


def test_pymupdf_parser_caches_text(tmp_path: Path) -> None:
    pdf_path = tmp_path / "paper.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "reproducible experiment")
    document.save(pdf_path)
    document.close()
    parser = LocalPdfParser(tmp_path / "cache", mode="pymupdf")
    first = parser.parse(pdf_path, "paper")
    second = parser.parse(pdf_path, "paper")
    assert first.parser == "pymupdf"
    assert "reproducible experiment" in first.text
    assert second.source_sha256 == first.source_sha256


def test_annotation_normalization_marks_unverified_evidence_unsure() -> None:
    parsed = ParsedDocument(
        source_path="paper.pdf",
        source_sha256="abc",
        parser="pymupdf",
        parser_status="ok",
        text="论文说明实验重复运行三次。",
        page_count=10,
        warnings=[],
        created_at="2026-08-20T00:00:00+00:00",
    )
    response = {
        "paper_summary": "实验论文",
        "mentor_comment": "论文选题明确，但应补充随机种子并报告方差。",
        "overall_confidence": 0.8,
        "issues": [
            {
                "dimension": "experiment.reproducibility",
                "issue_type": "missing_random_seed",
                "decision": "modify",
                "severity": "major",
                "score": 60,
                "evidence": {"section": "4.2", "page": 20, "quote": "原文中不存在的句子"},
                "rationale": "无法定位",
                "suggestion": "在4.2节补充随机种子。",
                "model_confidence": 0.9,
            }
        ],
    }
    result = normalize_annotation_response(
        paper_id="p1",
        paper_text=parsed.text,
        response=response,
        model_id="deepseek-v4-flash",
        parser=parsed,
        redaction_counts={},
    )
    record = result["records"][0]
    assert record["decision"] == "unsure"
    assert record["model_confidence"] == 0.4
    assert record["evidence"]["page"] is None
    assert record["adjudication_reason"] == "evidence_quote_not_found_in_input_excerpt"
