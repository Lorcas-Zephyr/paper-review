import pytest
from pathlib import Path
from core.review_engine import ReviewDecisionEngine

# 测试数据
TEST_AUDIT_DATA = [
    {
        "audit_agent": "Logic_Audit",
        "result_id": "RES001",
        "audit_point": "论文摘要逻辑一致性",
        "problem_level": "Critical",
        "confidence": 0.65,
        "evidence": "",  # 证据缺失
        "impact_scope": "核心部分"
    },
    {
        "audit_agent": "Code_Audit",
        "result_id": "RES002",
        "audit_point": "论文摘要逻辑一致性",
        "problem_level": "Minor",
        "confidence": 0.7,
        "evidence": "摘要中XX结论与实验数据不符",
        "impact_scope": "核心部分"
    },
    {
        "audit_agent": "Logic_Audit",
        "result_id": "RES003",
        "audit_point": "参考文献格式",
        "problem_level": "Minor",
        "confidence": 0.8,
        "evidence": "参考文献缺少DOI编号",
        "impact_scope": "非核心部分"
    }
]

@pytest.fixture
def review_engine():
    config_path = Path(__file__).resolve().parents[1] / "config" / "rule_config.json"
    return ReviewDecisionEngine(config_path=str(config_path))

def test_calculate_sort_score(review_engine):
    """测试排序得分计算"""
    score = review_engine.calculate_sort_score("Critical", "核心部分")
    assert score == 1.3  # 1.0*(1+0.3)
    score2 = review_engine.calculate_sort_score("Minor", "非核心部分")
    assert score2 == 0.22  # 0.2*(1+0.1)

def test_check_review_trigger(review_engine):
    """测试复核触发条件"""
    # 构造AuditResult对象
    from core.review_engine import AuditResult
    result = AuditResult(
        audit_agent="Logic_Audit",
        result_id="TEST001",
        audit_point="测试点",
        problem_level="Major",
        confidence=0.65,
        evidence="",
        impact_scope="核心部分"
    )
    trigger, mark_type, reason = review_engine.check_review_trigger(result)
    assert trigger is True
    assert mark_type in ["Conf_Low", "Evid_Missing"]

    grounded = result.model_copy(update={
        "confidence": 0.95,
        "evidence": "原文连续片段",
        "evidence_status": "strict",
        "evidence_method": "strict",
    })
    trigger, mark_type, _ = review_engine.check_review_trigger(grounded)
    assert trigger is False

    fuzzy = grounded.model_copy(update={"evidence_status": "fuzzy_candidate"})
    trigger, mark_type, reason = review_engine.check_review_trigger(fuzzy)
    assert trigger is True
    assert mark_type == "Evid_Missing"
    assert "fuzzy_candidate" in reason

def test_process_audit_results(review_engine):
    """测试完整处理流程"""
    sorted_results, review_marks = review_engine.process_audit_results(TEST_AUDIT_DATA)
    # 验证冲突检测（同一审核点有不同结论）
    assert len([m for m in review_marks if m.mark_type == "Agent_Conflict"]) == 1
    # 验证排序（Critical的得分最高）
    assert sorted_results[0].sort_score == 1.3
    # 验证复核标记数量
    assert len(review_marks) >= 2  # 证据缺失 + 冲突


def test_process_audit_results_preserves_evidence_status(review_engine):
    sorted_results, review_marks = review_engine.process_audit_results([
        {
            "audit_agent": "Experiment_Audit",
            "result_id": "RES-EVID",
            "audit_point": "实验可复现性",
            "problem_level": "Major",
            "confidence": 0.95,
            "evidence": "候选摘录",
            "evidence_validation": {
                "exists": True,
                "method": "fuzzy_candidate",
                "confidence": 0.52,
            },
            "impact_scope": "核心部分",
        }
    ])
    assert sorted_results[0].evidence_status == "fuzzy_candidate"
    assert sorted_results[0].evidence_method == "fuzzy_candidate"
    assert review_marks[0].mark_type == "Evid_Missing"

if __name__ == "__main__":
    pytest.main(["-v", "tests/test_review_engine.py"])
