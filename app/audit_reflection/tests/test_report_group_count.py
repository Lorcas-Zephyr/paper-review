from src.common.report_generator import report_generator


def test_report_describes_the_four_active_audit_groups():
    result = {
        "final_score": 88.0,
        "verdict": "良好",
        "critical_issues": [],
        "major_issues": [],
        "minor_issues": [],
        "plugin_metadata": {"conflict_resolution": {"resolved_issues": []}},
    }

    sections = (
        report_generator._build_executive_summary(result)
        + report_generator._build_audit_details(result)
        + report_generator._build_appendix(result)
    )
    text = "\n".join(sections)

    assert "4个专业审计组" in text
    assert "5个专业审计组" not in text
    assert "代码审计组" not in text
