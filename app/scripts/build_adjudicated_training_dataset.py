"""Export leakage-safe weighted data for lightweight classifiers/calibration.

The generator never trains or calls a language model. It joins the final proxy
labels and AI weak labels with local parsed-paper windows. Proxy labels have
weight 0.7, AI weak labels 0.2, and future human-confirmed labels can be added
at weight 1.0. The test split is rejected at every input boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping


SOURCE_WEIGHTS = {
    "human_confirmed": 1.0,
    "model_rules_adjudication": 0.7,
    "ai_weak_supervision": 0.2,
}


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


def load_manifest(path: Path) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} is not a JSON object")
            paper_id = str(row["paper_id"])
            split = str(row["split"])
            if split != "test":
                mapping[paper_id] = split
    return mapping


def load_paper_windows(parse_cache: Path, paper_ids: Iterable[str], max_chars: int) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for paper_id in sorted(set(paper_ids)):
        path = parse_cache / f"{paper_id}-paper.json"
        if not path.is_file():
            result[paper_id] = "[解析正文窗口缺失]"
            continue
        value = json.loads(path.read_text(encoding="utf-8"))
        text = str(value.get("text") or "").strip()
        if len(text) > max_chars:
            head = max_chars * 2 // 5
            tail = max_chars - head
            text = text[:head] + "\n[正文中间窗口省略]\n" + text[-tail:]
        result[paper_id] = text or "[解析正文为空]"
    return result


def evidence_text(row: Mapping[str, Any]) -> str:
    evidence = row.get("evidence")
    if isinstance(evidence, Mapping):
        return str(evidence.get("quote") or "").strip()
    return str(row.get("evidence_quote") or "").strip()


def make_input(row: Mapping[str, Any], paper_text: str, standard_id: str) -> str:
    parts = [
        f"评阅标准={standard_id}",
        f"论文={row.get('paper_id')}",
        f"维度={row.get('dimension')}",
        f"问题类型={row.get('issue_type')}",
        f"原文窗口:\n{paper_text}",
    ]
    evidence = evidence_text(row)
    if evidence:
        parts.append(f"候选证据:\n{evidence}")
    return "\n\n".join(parts)


def row_from_label(row: Mapping[str, Any], paper_text: str, source: str, standard_id: str) -> Dict[str, Any]:
    weight = SOURCE_WEIGHTS[source]
    decision = str(row.get("decision") or "unsure")
    severity = str(row.get("severity") or "minor")
    return {
        "sample_id": str(row["sample_id"]),
        "paper_id": str(row["paper_id"]),
        "split": str(row["split"]),
        "input": make_input(row, paper_text, standard_id),
        "paper_text_window": paper_text,
        "target": {
            "dimension": row.get("dimension"),
            "issue_type": row.get("issue_type"),
            "decision": decision,
            "severity": severity,
            "evidence": evidence_text(row),
            "rationale": row.get("rationale"),
            "suggestion": row.get("suggestion"),
        },
        "label_source": source,
        "label_weight": weight,
        "review_standard_version": standard_id,
        "proxy_gold_status": row.get("proxy_gold_status") if source == "model_rules_adjudication" else None,
        "source_sha256": hashlib.sha256(json.dumps(dict(row), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
    }


def build_dataset(
    *,
    manifest: Path,
    proxy_path: Path,
    ai_path: Path,
    parse_cache: Path,
    standard_id: str,
    max_chars: int,
) -> tuple[Dict[str, list[Dict[str, Any]]], Dict[str, Any]]:
    splits = load_manifest(manifest)
    proxy = read_jsonl(proxy_path)
    ai = read_jsonl(ai_path)
    proxy_ids = {str(row["sample_id"]) for row in proxy}
    usable_proxy = [row for row in proxy if splits.get(str(row["paper_id"])) == str(row["split"])]
    usable_ai = [
        row for row in ai
        if splits.get(str(row["paper_id"])) == str(row["split"])
        and str(row["sample_id"]) not in proxy_ids
    ]
    paper_text = load_paper_windows(parse_cache, [row["paper_id"] for row in usable_proxy + usable_ai], max_chars)
    outputs: Dict[str, list[Dict[str, Any]]] = {"train": [], "validation": []}
    for row in usable_proxy:
        outputs[str(row["split"])].append(row_from_label(row, paper_text[str(row["paper_id"])], "model_rules_adjudication", standard_id))
    for row in usable_ai:
        outputs[str(row["split"])].append(row_from_label(row, paper_text[str(row["paper_id"])], "ai_weak_supervision", standard_id))
    summary = {
        "label_weights": SOURCE_WEIGHTS,
        "proxy_records": len(usable_proxy),
        "ai_weak_records": len(usable_ai),
        "excluded_ai_duplicates_replaced_by_proxy": len(ai) - len(usable_ai),
        "counts_by_split": {split: len(rows) for split, rows in outputs.items()},
        "counts_by_source": dict(Counter(row["label_source"] for rows in outputs.values() for row in rows)),
        "test_rows_included": 0,
        "split_policy": "paper-level train/validation only; frozen test excluded",
        "review_standard_version": standard_id,
    }
    return outputs, summary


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
    parser.add_argument("--manifest", type=Path, default=Path("papers/manifest.jsonl"))
    parser.add_argument("--proxy", type=Path, default=Path("outputs/annotations_full/human_reviews/final_proxy_reference_282.jsonl"))
    parser.add_argument("--ai", type=Path, default=Path("outputs/annotations_full/ai_generated.jsonl"))
    parser.add_argument("--parse-cache", type=Path, default=Path("outputs/annotations_full/parse-cache"))
    parser.add_argument("--standard-id", default="review-standard-v1")
    parser.add_argument("--max-paper-chars", type=int, default=12000)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/experiments"))
    args = parser.parse_args()
    outputs, summary = build_dataset(
        manifest=args.manifest,
        proxy_path=args.proxy,
        ai_path=args.ai,
        parse_cache=args.parse_cache,
        standard_id=args.standard_id,
        max_chars=args.max_paper_chars,
    )
    for split, rows in outputs.items():
        write_jsonl(args.output_dir / f"adjudicated_{split}.jsonl", rows)
    summary["outputs"] = {split: f"adjudicated_{split}.jsonl" for split in outputs}
    (args.output_dir / "adjudicated_dataset_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
