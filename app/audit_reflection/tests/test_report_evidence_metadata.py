from src.common.report_generator import MarkdownReportGenerator


def test_report_exposes_evidence_status_counts_and_review_queue(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    content = "\n".join(
        generator._build_evidence_validation(
            {
                "plugin_metadata": {
                    "evidence_status_counts": {
                        "strict": 2,
                        "fuzzy_candidate": 3,
                        "ungrounded": 1,
                    },
                    "evidence_review_required_count": 4,
                }
            }
        )
    )
    assert "### 4.4 证据定位状态" in content
    assert "**strict**: 2 条" in content
    assert "**fuzzy_candidate**: 3 条" in content
    assert "**高风险证据待复核**: 4 条" in content
    assert "候选命中" in content
