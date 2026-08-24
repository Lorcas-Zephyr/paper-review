import json
import re
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from pydantic import BaseModel, Field, validator

# 与 orchestrator / conflict_resolver 中 group_id 含义一致（字符串 group_id 也能解析）
_GROUP_ID_FALLBACK_NAMES: Dict[int, str] = {
    2: "格式审计组",
    3: "逻辑审计组",
    4: "代码审计组",
    5: "实验数据审计组",
    6: "文献审计组",
}


def _parse_group_id_int(group_id: Any) -> Optional[int]:
    if group_id is None or group_id == "":
        return None
    try:
        return int(str(group_id).strip())
    except (TypeError, ValueError):
        return None


# ====================== 数据模型定义 ======================
class AuditResult(BaseModel):
    """审计组输出结果模型"""
    audit_agent: str = Field(..., description="审计组标识，如Logic_Audit/Code_Audit")
    result_id: str = Field(..., description="审计结果唯一ID")
    audit_point: str = Field(..., description="论文审核点")
    problem_level: str = Field(..., description="问题等级：Critical/Major/Minor/None")
    confidence: float = Field(..., ge=0.0, le=1.0, description="置信度（0-1）")
    evidence: str = Field(..., description="问题证据")
    evidence_status: str = Field(
        default="unverified",
        description="证据状态：strict/loose/fuzzy_candidate/ungrounded/missing/unverified",
    )
    evidence_method: str = Field(default="", description="证据定位方法")
    evidence_validation_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    impact_scope: str = Field(default="无明确范围", description="影响范围：核心部分/非核心部分/无明确范围")
    audit_time: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    @validator("problem_level")
    def validate_problem_level(cls, v):
        valid_levels = ["Critical", "Major", "Minor", "None"]
        if v not in valid_levels:
            raise ValueError(f"问题等级必须是{valid_levels}中的一种")
        return v

    @validator("impact_scope")
    def validate_impact_scope(cls, v):
        valid_scopes = ["核心部分", "非核心部分", "无明确范围"]
        if v not in valid_scopes:
            raise ValueError(f"影响范围必须是{valid_scopes}中的一种")
        return v


class ReviewMarkResult(BaseModel):
    """人工复核标记结果"""
    review_mark_id: str = Field(
        default_factory=lambda: f"RM-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}")
    audit_point: str = Field(...)
    related_agents: List[str] = Field(...)
    mark_type: str = Field(..., description="Conf_Low/Agent_Conflict/Evid_Missing")
    trigger_reason: str = Field(...)
    confidence_scores: Dict[str, float] = Field(...)
    mark_priority: str = Field(...)
    related_result_ids: List[str] = Field(...)
    generate_time: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class SortedAuditResult(BaseModel):
    """排序后的审计结果"""
    result_id: str = Field(...)
    audit_agent: str = Field(...)
    audit_point: str = Field(...)
    problem_level: str = Field(...)
    sort_score: float = Field(..., description="排序得分，保留2位小数")
    mark_status: str = Field(..., description="是否标记复核：是/否")
    priority_rank: int = Field(...)
    evidence_status: str = Field(default="unverified")
    evidence_method: str = Field(default="")


# ====================== 核心引擎类 ======================
class ReviewDecisionEngine:
    def __init__(self, config_path: str = "config/rule_config.json"):
        """初始化规则引擎，加载配置文件"""
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = json.load(f)
        self.weight_config = self.config["weight_config"]
        self.review_config = self.config["review_trigger"]
        self.field_mapping = self.config["field_mapping"]

    @staticmethod
    def _strict_normalize(value: str) -> str:
        return re.sub(r"\s+", "", value or "").replace("[REDACTED]", "")

    @staticmethod
    def _loose_normalize(value: str) -> str:
        value = re.sub(r"<[^>]+>", " ", value or "")
        value = value.replace("[REDACTED]", "").lower()
        return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", value)

    @classmethod
    def _classify_evidence(cls, quote: str, paper_content: str) -> Tuple[str, str]:
        """Classify a quote without treating fuzzy candidates as verified."""
        if not quote:
            return "missing", "none"
        strict_quote = cls._strict_normalize(quote)
        strict_paper = cls._strict_normalize(paper_content)
        if len(strict_quote) >= 6 and strict_quote in strict_paper:
            return "strict", "strict"
        loose_quote = cls._loose_normalize(quote)
        loose_paper = cls._loose_normalize(paper_content)
        if len(loose_quote) >= 6 and loose_quote in loose_paper:
            return "loose", "loose_normalized"
        if len(loose_quote) >= 36 and loose_paper:
            chunks = [loose_quote[index:index + 12] for index in range(0, len(loose_quote) - 11, 8)]
            hits = sum(chunk in loose_paper for chunk in chunks)
            if len(chunks) >= 3 and hits / len(chunks) >= 0.70:
                return "fuzzy_candidate", "fuzzy_candidate_search"
        return "ungrounded", "none"

    def _normalize_audit_fields(
        self,
        raw_audit_data: Dict[str, Any],
        paper_content: Optional[str] = None,
    ) -> Dict[str, Any]:
        """字段标准化：统一不同审计组的字段命名"""
        normalized_data = {}
        for old_field, new_field in self.field_mapping["audit_result"].items():
            value = raw_audit_data.get(old_field, raw_audit_data.get(new_field, ""))

            # 特殊处理：level字段映射
            if new_field == "problem_level" and value:
                # 将Info映射为None，Warning映射为Minor
                level_mapping = {
                    "Info": "None",
                    "Pass": "None",
                    "Warning": "Minor",
                    "Critical": "Critical",
                    "Major": "Major",
                    "Minor": "Minor",
                    "None": "None"
                }
                value = level_mapping.get(value, value)

            # 特殊处理：score字段转换为confidence（0-100转为0-1）
            if new_field == "confidence" and value:
                try:
                    score_val = float(value)
                    if score_val > 1:  # 如果是0-100范围，转换为0-1
                        value = score_val / 100.0
                    else:
                        value = score_val
                except (ValueError, TypeError):
                    value = 0.5  # 默认置信度

            normalized_data[new_field] = value

        # 实际 Agent payload 还会使用 level/score/point 等短字段；统一别名
        # 后再执行下方的分数和证据策略，避免整条 Finding 因字段名差异被跳过。
        aliases = {
            "audit_point": ("point", "audit_point", "old_audit_point"),
            "problem_level": ("level", "audit_level", "problem_level", "old_problem_level"),
            "confidence": ("confidence", "model_confidence", "score", "old_confidence"),
        }
        for target, keys in aliases.items():
            if normalized_data.get(target) in (None, ""):
                for key in keys:
                    if raw_audit_data.get(key) not in (None, ""):
                        normalized_data[target] = raw_audit_data[key]
                        break

        if normalized_data.get("problem_level"):
            level_mapping = {
                "Info": "None", "Pass": "None", "Warning": "Minor",
                "Critical": "Critical", "Major": "Major", "Minor": "Minor", "None": "None",
            }
            normalized_data["problem_level"] = level_mapping.get(
                str(normalized_data["problem_level"]), normalized_data["problem_level"]
            )
        if normalized_data.get("confidence") not in (None, ""):
            try:
                confidence = float(normalized_data["confidence"])
                normalized_data["confidence"] = confidence / 100.0 if confidence > 1 else confidence
            except (TypeError, ValueError):
                normalized_data["confidence"] = 0.5

        # 不同 Agent 使用 evidence_quote / evidence 两种字段名；统一到 evidence。
        if not normalized_data.get("evidence"):
            normalized_data["evidence"] = raw_audit_data.get("evidence_quote", "") or ""

        # 补充其他必要字段
        for key in ["audit_agent", "result_id"]:
            normalized_data[key] = raw_audit_data.get(key, "")

        # impact_scope默认值
        if not normalized_data.get("impact_scope"):
            normalized_data["impact_scope"] = "无明确范围"

        # 证据校验由解析/grounding阶段完成；引擎只消费其结构化结果。
        # 没有校验结果时保持 unverified，不能把模型摘录默认为可信证据。
        validation = raw_audit_data.get("evidence_validation")
        if not isinstance(validation, dict):
            validation = raw_audit_data.get("evidence_grounding")
        if isinstance(validation, dict):
            exists = validation.get("exists")
            method = str(validation.get("method") or "")
            if exists is False:
                status = "ungrounded"
            elif method in {"exact", "strict"}:
                status = "strict"
            elif method in {"loose", "normalized"}:
                status = "loose"
            elif method in {"fuzzy", "fuzzy_candidate", "semantic"}:
                status = "fuzzy_candidate"
            else:
                status = str(validation.get("status") or "unverified")
            normalized_data["evidence_status"] = status
            normalized_data["evidence_method"] = method
            normalized_data["evidence_validation_confidence"] = validation.get("confidence", 0.0) or 0.0
        elif not str(normalized_data.get("evidence") or "").strip():
            normalized_data["evidence_status"] = "missing"
        elif paper_content:
            status, method = self._classify_evidence(str(normalized_data.get("evidence") or ""), paper_content)
            normalized_data["evidence_status"] = status
            normalized_data["evidence_method"] = method
        else:
            normalized_data["evidence_status"] = str(raw_audit_data.get("evidence_status") or "unverified")
            normalized_data["evidence_method"] = str(raw_audit_data.get("evidence_method") or "")

        # Accept explicit top-level fields from already-normalized findings.
        if raw_audit_data.get("evidence_status"):
            normalized_data["evidence_status"] = str(raw_audit_data["evidence_status"])
        if raw_audit_data.get("evidence_method"):
            normalized_data["evidence_method"] = str(raw_audit_data["evidence_method"])
        if raw_audit_data.get("evidence_validation_confidence") is not None:
            normalized_data["evidence_validation_confidence"] = raw_audit_data["evidence_validation_confidence"]

        return normalized_data

    def calculate_sort_score(self, problem_level: str, impact_scope: str) -> float:
        """计算排序得分：基础权重 × (1 + 附加权重)"""
        base_weight = self.weight_config["problem_level"].get(problem_level, 0.0)
        additional_weight = self.weight_config["impact_scope"].get(impact_scope, 0.0)
        sort_score = base_weight * (1 + additional_weight)
        return round(sort_score, 2)

    def check_review_trigger(self, audit_result: AuditResult) -> Tuple[bool, str, str]:
        """检查是否触发人工复核"""
        # 1. 检查置信度阈值（按审计组类型适配）
        audit_type = audit_result.audit_agent
        threshold = self.review_config["audit_type_threshold"].get(audit_type,
                                                                   self.review_config["confidence_threshold"])

        # 忽略对 confidence == 0 的低置信度报警，因为有些Agent没有提供这个字段，默认转换后可能为 0
        if 0 < audit_result.confidence < threshold:
            return True, "Conf_Low", f"置信度{audit_result.confidence}低于阈值{threshold}"

        # 2. 高风险结论没有可定位证据时必须进入人工复核。
        # fuzzy_candidate 只代表检索候选，不等于已验证的原文证据。
        if audit_result.problem_level in {"Critical", "Major"} and audit_result.evidence_status not in {"strict", "loose"}:
            status = audit_result.evidence_status
            return True, "Evid_Missing", f"高风险问题证据状态为 {status}，尚未形成可审计原文定位"

        return False, "", ""

    def detect_agent_conflict(self, audit_results: List[AuditResult]) -> List[ReviewMarkResult]:
        """检测多组审计结果冲突"""
        conflict_marks = []
        # 按审核点分组
        audit_point_groups = {}
        for result in audit_results:
            if result.audit_point not in audit_point_groups:
                audit_point_groups[result.audit_point] = []
            audit_point_groups[result.audit_point].append(result)

        # 检查每组是否存在冲突
        for audit_point, results in audit_point_groups.items():
            if len(results) < self.review_config["conflict_group_threshold"]:
                continue

            # 提取不同审计组的问题等级
            problem_levels = {r.audit_agent: r.problem_level for r in results}
            if len(set(problem_levels.values())) > 1:
                # 存在冲突，生成标记
                related_agents = list(problem_levels.keys())
                confidence_scores = {r.audit_agent: r.confidence for r in results}
                related_result_ids = [r.result_id for r in results]

                mark = ReviewMarkResult(
                    audit_point=audit_point,
                    related_agents=related_agents,
                    mark_type="Agent_Conflict",
                    trigger_reason=f"{len(results)}个审计组结论冲突：{problem_levels}",
                    confidence_scores=confidence_scores,
                    mark_priority="高",
                    related_result_ids=related_result_ids
                )
                conflict_marks.append(mark)

        return conflict_marks

    def process_audit_results(
        self,
        raw_audit_list: List[Dict[str, Any]],
        paper_content: Optional[str] = None,
    ) -> Tuple[
        List[SortedAuditResult], List[ReviewMarkResult]]:
        """处理审计结果：排序+复核标记"""
        # 1. 字段标准化
        normalized_results = []
        for raw_group in raw_audit_list:
            # 提取group信息
            group_id = raw_group.get("group_id", "")
            explicit_gn = (raw_group.get("group_name") or "").strip()
            if explicit_gn:
                group_name = explicit_gn
            else:
                gid_int = _parse_group_id_int(group_id)
                group_name = _GROUP_ID_FALLBACK_NAMES.get(gid_int, f"审计组{group_id}")

            # 处理audit_results数组
            audit_results = raw_group.get("audit_results", [])
            gid_key = str(group_id).strip().replace(" ", "")
            for j, raw_data in enumerate(audit_results):
                # 添加group信息到每条结果
                raw_data["audit_agent"] = group_name
                base = (raw_data.get("result_id") or raw_data.get("id") or "").strip()
                # 全空或重复的 id 会导致反思阶段按 result_id 回填 description 时错配到其他组条目
                synthetic = f"g{gid_key}-i{j}" + (f"-{base}" if base else "")
                raw_data["result_id"] = synthetic
                raw_data["id"] = synthetic

                normalized_data = self._normalize_audit_fields(raw_data, paper_content=paper_content)
                try:
                    audit_result = AuditResult(**normalized_data)
                    normalized_results.append(audit_result)
                except Exception as e:
                    print(f"数据标准化失败：{e}，跳过该条数据")
                    continue

        # 2. 检查单条记录的复核触发条件
        single_review_marks = []
        for result in normalized_results:
            trigger, mark_type, reason = self.check_review_trigger(result)
            if trigger:
                mark = ReviewMarkResult(
                    audit_point=result.audit_point,
                    related_agents=[result.audit_agent],
                    mark_type=mark_type,
                    trigger_reason=reason,
                    confidence_scores={result.audit_agent: result.confidence},
                    mark_priority="中",
                    related_result_ids=[result.result_id]
                )
                single_review_marks.append(mark)

        # 3. 检测多组冲突
        conflict_marks = self.detect_agent_conflict(normalized_results)
        all_review_marks = single_review_marks + conflict_marks

        # 4. 计算排序得分并排序
        sorted_results = []
        for idx, result in enumerate(normalized_results):
            sort_score = self.calculate_sort_score(result.problem_level, result.impact_scope)
            # 判断是否被标记复核
            mark_status = "是" if any(
                mark.audit_point == result.audit_point and result.audit_agent in mark.related_agents
                for mark in all_review_marks
            ) else "否"

            sorted_result = SortedAuditResult(
                result_id=result.result_id,
                audit_agent=result.audit_agent,
                audit_point=result.audit_point,
                problem_level=result.problem_level,
                sort_score=sort_score,
                mark_status=mark_status,
                priority_rank=0,  # 后续统一排序
                evidence_status=result.evidence_status,
                evidence_method=result.evidence_method,
            )
            sorted_results.append(sorted_result)

        # 按得分降序排序，分配排名
        sorted_results.sort(key=lambda x: x.sort_score, reverse=True)
        for idx, res in enumerate(sorted_results):
            res.priority_rank = idx + 1

        return sorted_results, all_review_marks
