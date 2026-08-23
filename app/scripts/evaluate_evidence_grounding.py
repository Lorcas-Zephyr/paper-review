"""Measure evidence grounding against the full local parsed paper text.

The report uses strict normalized substring matching. It reports grounding
precision/coverage for AI and proxy evidence separately. True evidence recall
is marked ``not_estimable`` until a human evidence-span gold set exists; a
system cannot infer recall from its own predicted quotes.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping


def read_jsonl(path: Path) -> list[Dict[str, Any]]:
    rows: list[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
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


def normalize(value: str) -> str:
    return re.sub(r"\s+", "", value or "").replace("[REDACTED]", "")


def quote_from_row(row: Mapping[str, Any]) -> str:
    evidence = row.get("evidence")
    if isinstance(evidence, Mapping):
        return str(evidence.get("quote") or "").strip()
    target = row.get("target")
    if isinstance(target, Mapping):
        return str(target.get("evidence") or "").strip()
    return str(row.get("evidence_quote") or "").strip()


def load_texts(parse_cache: Path, paper_ids: Iterable[str]) -> Dict[str, str]:
    texts: Dict[str, str] = {}
    for paper_id in sorted(set(str(value) for value in paper_ids)):
        path = parse_cache / f"{paper_id}-paper.json"
        if not path.is_file():
            texts[paper_id] = ""
            continue
        value = json.loads(path.read_text(encoding="utf-8"))
        texts[paper_id] = normalize(str(value.get("text") or ""))
    return texts


def evaluate_rows(rows: Iterable[Mapping[str, Any]], texts: Mapping[str, str], source: str) -> Dict[str, Any]:
    rows = list(rows)
    with_quote = [row for row in rows if quote_from_row(row)]
    grounded = 0
    missing_paper_text = 0
    by_split: Counter[str] = Counter()
    grounded_by_split: Counter[str] = Counter()
    for row in with_quote:
        paper_text = texts.get(str(row.get("paper_id")), "")
        split = str(row.get("split") or "unknown")
        by_split[split] += 1
        if not paper_text:
            missing_paper_text += 1
            continue
        quote = normalize(quote_from_row(row))
        if len(quote) >= 6 and quote in paper_text:
            grounded += 1
            grounded_by_split[split] += 1
    denominator = len(with_quote)
    return {
        "source": source,
        "records": len(rows),
        "records_with_evidence": denominator,
        "grounded_records": grounded,
        "ungrounded_records": denominator - grounded,
        "missing_paper_text_records": missing_paper_text,
        "grounding_precision": grounded / denominator if denominator else None,
        "evidence_coverage": denominator / len(rows) if rows else None,
        "grounding_by_split": {
            split: {
                "records_with_evidence": by_split[split],
                "grounded_records": grounded_by_split[split],
                "grounding_precision": grounded_by_split[split] / by_split[split] if by_split[split] else None,
            }
            for split in sorted(by_split)
        },
        "evidence_recall": {
            "status": "not_estimable",
            "reason": "no independent human evidence-span gold set",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=Path("outputs/annotations_full/ai_generated.jsonl"))
    parser.add_argument("--proxy", type=Path, default=Path("outputs/annotations_full/human_reviews/final_proxy_reference_282.jsonl"))
    parser.add_argument("--parse-cache", type=Path, default=Path("outputs/annotations_full/parse-cache"))
    parser.add_argument("--output", type=Path, default=Path("outputs/experiments/evidence_grounding.json"))
    args = parser.parse_args()
    annotations = read_jsonl(args.annotations)
    proxy = read_jsonl(args.proxy)
    texts = load_texts(args.parse_cache, [row.get("paper_id") for row in annotations + proxy])
    report = {
        "metric": "strict_normalized_substring_grounding",
        "data_policy": "non-test AI/proxy rows only; frozen test excluded",
        "paper_text_count": sum(bool(value) for value in texts.values()),
        "ai": evaluate_rows(annotations, texts, "ai_generated"),
        "proxy": evaluate_rows(proxy, texts, "model_rules_adjudication"),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
