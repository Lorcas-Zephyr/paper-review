"""Build a privacy-preserving CSV manifest and data card from the paper manifest."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping


def load_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def annotation_status(paper_id: str, annotation_dir: Path, error_dir: Path) -> str:
    if (annotation_dir / f"{paper_id}.json").is_file():
        return "ai_generated"
    if (error_dir / f"{paper_id}.json").is_file():
        return "ai_failed"
    return "not_run_frozen_test"


def load_optional_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def build_card(rows: list[Mapping[str, Any]], output_csv: Path, output_md: Path, annotation_root: Path) -> Dict[str, Any]:
    annotation_dir = annotation_root / "papers"
    error_dir = annotation_root / "errors"
    fields = [
        "paper_id", "split", "paper_path", "paper_sha256", "paper_size_bytes",
        "paper_pages", "review_count", "annotation_status", "source_access",
    ]
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in sorted(rows, key=lambda value: str(value["paper_id"])):
            paper_id = str(row["paper_id"])
            writer.writerow({
                "paper_id": paper_id,
                "split": row.get("split"),
                "paper_path": row.get("paper_path"),
                "paper_sha256": row.get("paper_sha256"),
                "paper_size_bytes": row.get("paper_size_bytes"),
                "paper_pages": row.get("paper_pages"),
                "review_count": row.get("review_count", 0),
                "annotation_status": annotation_status(paper_id, annotation_dir, error_dir),
                "source_access": "controlled_local_only",
            })

    split_counts = Counter(str(row.get("split")) for row in rows)
    statuses = Counter(annotation_status(str(row["paper_id"]), annotation_dir, error_dir) for row in rows)
    human_root = annotation_root / "human_reviews"
    coverage = load_optional_json(human_root / "review_coverage.json")
    provisional = load_optional_json(human_root / "provisional_human_gold_summary.json")
    action_queue = load_optional_json(human_root / "adjudication_queue_summary.json")
    model_adjudication = load_optional_json(human_root / "model_adjudication_summary.json")
    final_proxy = load_optional_json(human_root / "final_proxy_reference_summary.json")
    training_summary = load_optional_json(annotation_root.parent / "experiments" / "adjudicated_dataset_summary.json")
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_md.write_text(
        "\n".join([
            "# 数据卡",
            "",
            "本数据卡由 `build_dataset_card.py` 从 `papers/manifest.jsonl` 生成。原始 PDF 仅保留在受控本地目录，不进入 Git；CSV 只包含路径、哈希、规模和划分元数据。",
            "",
            "## 规模",
            "",
            f"- 论文总数：{len(rows)}",
            f"- 划分：train={split_counts.get('train', 0)}，validation={split_counts.get('validation', 0)}，test={split_counts.get('test', 0)}",
            f"- AI 标注状态：{dict(statuses)}",
            f"- 人工复核覆盖：双人={coverage.get('double_review_records', 0)}，单人={coverage.get('single_review_records', 0)}，结题门槛=282 条双人记录",
            f"- 双人复核候选：总数={provisional.get('double_review_records', 0)}，核心字段完全一致={provisional.get('consensus_candidate_records', 0)}，待裁决={provisional.get('needs_adjudication_records', 0)}",
            f"- 裁决行动队列：{action_queue.get('action_records', 0)} 条；test 纳入={action_queue.get('test_rows_included', 0)} 条",
            f"- 模型辅助裁决参考集：{model_adjudication.get('model_adjudicated_records', 0)} 条；冲突记录={model_adjudication.get('records_with_conflicts', 0)} 条；不作为人工金标准",
            f"- 最终代理参考集：{final_proxy.get('records', 0)} 条；标准版本={final_proxy.get('review_standard_version', 'not_generated')}；test 纳入={final_proxy.get('test_rows_included', 0)} 条",
            f"- 轻量训练导出：train={training_summary.get('counts_by_split', {}).get('train', 0)}，validation={training_summary.get('counts_by_split', {}).get('validation', 0)}；test 纳入={training_summary.get('test_rows_included', 0)} 条",
            "- 测试集规则：test 仅用于最终指标，标签、评语和正文不得进入训练、RAG、Few-shot 或 Prompt 调参。",
            "",
            "## 字段与治理",
            "",
            "- `paper_sha256` 用于确认本地文件未被替换；`paper_path` 不代表公开下载地址。",
            "- 评语与论文正文的导出样本须经过脱敏；发布前必须再次执行敏感信息扫描。",
            "- AI 生成标注标记为 `ai_generated`，失败样本标记为 `ai_failed`，不得冒充人工金标准。",
            "- 人工复核文件必须单独记录 annotator、时间、版本和裁决者，Kappa 只从两名独立人工复核者计算。",
            "",
            "## 可复现命令",
            "",
            "```powershell",
            ".venv\\Scripts\\python.exe app/scripts/build_dataset_card.py",
            "```",
            "",
        ]) + "\n",
        encoding="utf-8",
    )
    return {
        "rows": len(rows),
        "split_counts": dict(split_counts),
        "annotation_status": dict(statuses),
            "human_review": {
            "double_review_records": coverage.get("double_review_records", 0),
            "single_review_records": coverage.get("single_review_records", 0),
            "required_double_review_records": 282,
            "provisional_consensus_records": provisional.get("consensus_candidate_records", 0),
            "provisional_needs_adjudication_records": provisional.get("needs_adjudication_records", 0),
            "adjudication_action_records": action_queue.get("action_records", 0),
            "model_adjudicated_records": model_adjudication.get("model_adjudicated_records", 0),
            "model_adjudication_conflict_records": model_adjudication.get("records_with_conflicts", 0),
            "model_adjudication_gold_status": model_adjudication.get(
                "gold_status", "not_generated"
            ),
            "final_proxy_records": final_proxy.get("records", 0),
            "final_proxy_gold_status": final_proxy.get("proxy_gold_status", "not_generated"),
            "review_standard_version": final_proxy.get("review_standard_version", "not_generated"),
            "training_export": training_summary.get("counts_by_split", {}),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("papers/manifest.jsonl"))
    parser.add_argument("--output-csv", type=Path, default=Path("outputs/dataset_manifest.csv"))
    parser.add_argument("--output-card", type=Path, default=Path("outputs/data_card.md"))
    parser.add_argument("--annotation-root", type=Path, default=Path("outputs/annotations_full"))
    args = parser.parse_args()
    rows = list(load_jsonl(args.manifest))
    if not rows:
        raise SystemExit("manifest is empty")
    print(json.dumps(build_card(rows, args.output_csv, args.output_card, args.annotation_root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
