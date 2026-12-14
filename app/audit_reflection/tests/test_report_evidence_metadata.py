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


def test_user_facing_report_does_not_expose_raw_conflict_resolution_comments(tmp_path):
    comments = [
        "格式审计组的发现正确。缩写应在首次使用时定义，但此处问题较轻，属于格式规范问题。",
        "格式审计组指出的括号位置不一致属于细微格式问题，不影响引用正确性，但建议统一以提升专业性。",
        "格式审计组指出的问题属实，属于排版细节问题，建议修正以提升可读性。",
        "格式审计组指出的问题与数学符号标点问题同源，属于格式细节，建议统一修正。",
        "格式审计组指出的术语不一致属于格式问题；文献审计组的引用格式结论不覆盖此项，因此两者不矛盾。",
    ]
    resolution = {
        "resolved_issues": [
            {"agent1_name": "文献审计组", "agent2_name": "格式审计组", "resolved_comment": text}
            for text in comments
        ]
    }
    result = {"plugin_metadata": {"conflict_resolution": resolution}}
    generator = MarkdownReportGenerator(output_dir=tmp_path)

    visible_text = "\n".join(generator._build_conflict_resolution(result))

    assert all(comment not in visible_text for comment in comments)
    assert result["plugin_metadata"]["conflict_resolution"] is resolution



def test_downloaded_mentor_review_preserves_paragraph_breaks_and_technical_values(tmp_path):
    generator = MarkdownReportGenerator(output_dir=tmp_path)
    prose = "论文中CODET的pass@1为65.8%，实验设置仍需说明。\n\n术语应统一，AlphaCode-C的名称需作解释。"
    result = {"mentor_dialogue": {"conversation": [{"role": "mentor", "content": prose}]}}
    text = "\n".join(generator._build_mentor_dialogue(result))
    assert prose in text
    assert "\n\n术语应统一" in text
