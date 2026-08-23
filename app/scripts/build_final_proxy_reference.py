"""Version the model-assisted 282-row adjudication against review-standard-v1.

This command does not change reviewer values. It creates a final project proxy
reference with explicit provenance, policy version, and test-split safeguards.
It must never be described as mentor-confirmed human gold.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping


def read_jsonl(path: Path) -> list[Dict[str, Any]]:
    rows: list[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            if row.get("split") == "test":
                raise ValueError(f"{path}:{line_number}: test rows are frozen")
            rows.append(row)
    return rows


def load_standard(path: Path) -> Dict[str, Any]:
    standard = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(standard, dict) or standard.get("standard_id") != "review-standard-v1":
        raise ValueError("standard must be review-standard-v1")
    policy = standard.get("adjudication_policy")
    if not isinstance(policy, dict) or policy.get("test_split") != "frozen_and_excluded":
        raise ValueError("standard must freeze the test split")
    return standard


def build_proxy(rows: Iterable[Mapping[str, Any]], standard: Mapping[str, Any]) -> list[Dict[str, Any]]:
    policy = standard["adjudication_policy"]
    result: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for source in rows:
        sample_id = str(source.get("sample_id") or "")
        if not sample_id:
            raise ValueError("proxy record has no sample_id")
        if sample_id in seen:
            raise ValueError(f"duplicate sample_id: {sample_id}")
        seen.add(sample_id)
        if source.get("split") == "test":
            raise ValueError(f"test rows are frozen: {sample_id}")
        row = dict(source)
        row.update(
            {
                "review_standard_version": standard["standard_id"],
                "label_source": "model_rules_adjudication",
                "proxy_gold_status": "final_proxy_reference_only",
                "gold_status": "model_adjudicated_not_human_gold",
                "decision_policy": {
                    "equal_reviewer_values": policy.get("equal_reviewer_values", "copy_consensus"),
                    "accept_modify_conflict": policy.get("accept_modify_conflict", "modify"),
                    "reject_positive_conflict": policy.get("reject_positive_conflict", "modify"),
                    "severity_conflict": policy.get("severity_conflict", "highest_non_pass"),
                    "evidence_conflict": policy.get("evidence_conflict", "prefer_ai_matching_quote_else_longest_context"),
                },
                "human_gold_claim_allowed": False,
            }
        )
        result.append(row)
    return result


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/model_adjudicated_reference_282.jsonl"),
    )
    parser.add_argument("--standard", type=Path, default=Path("docs/review-standard-v1.json"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/final_proxy_reference_282.jsonl"),
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/final_proxy_reference_summary.json"),
    )
    args = parser.parse_args()
    standard = load_standard(args.standard)
    rows = build_proxy(read_jsonl(args.input), standard)
    count = write_jsonl(args.output, rows)
    summary = {
        "records": count,
        "review_standard_version": standard["standard_id"],
        "label_source": "model_rules_adjudication",
        "proxy_gold_status": "final_proxy_reference_only",
        "gold_status": "model_adjudicated_not_human_gold",
        "test_rows_included": sum(row.get("split") == "test" for row in rows),
        "human_gold_claim_allowed": False,
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
