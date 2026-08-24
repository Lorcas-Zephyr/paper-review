"""Build an auditable evidence-span review queue.

The queue is deliberately separate from model labels.  A strict or loose
substring match is an automatically verified candidate, while fuzzy matches
only help a reviewer find the likely source passage.  No fuzzy candidate is
promoted to verified evidence without an explicit human decision.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping

try:
    from scripts.evaluate_evidence_grounding import loose_normalize, normalize, quote_from_row
except ModuleNotFoundError:  # direct execution from app/scripts
    from evaluate_evidence_grounding import loose_normalize, normalize, quote_from_row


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


def load_paper_text(parse_cache: Path, paper_id: str) -> str:
    path = parse_cache / f"{paper_id}-paper.json"
    if not path.is_file():
        return ""
    value = json.loads(path.read_text(encoding="utf-8"))
    return str(value.get("text") or "")


def fuzzy_candidate(quote: str, paper_text: str) -> Dict[str, Any]:
    normalized_quote = loose_normalize(quote)
    normalized_paper = loose_normalize(paper_text)
    if len(normalized_quote) < 36 or not normalized_paper:
        return {"hit": False, "chunk_count": 0, "hit_count": 0, "hit_rate": 0.0}
    chunks = [normalized_quote[index : index + 12] for index in range(0, len(normalized_quote) - 11, 8)]
    hits = sum(chunk in normalized_paper for chunk in chunks)
    rate = hits / len(chunks) if chunks else 0.0
    return {
        "hit": rate >= 0.70 and len(chunks) >= 3,
        "chunk_count": len(chunks),
        "hit_count": hits,
        "hit_rate": rate,
    }


def classify_evidence(quote: str, paper_text: str) -> Dict[str, Any]:
    strict_quote = normalize(quote)
    strict_paper = normalize(paper_text)
    loose_quote = loose_normalize(quote)
    loose_paper = loose_normalize(paper_text)
    if not quote:
        return {
            "status": "missing",
            "method": "none",
            "strict_match": False,
            "loose_match": False,
            "fuzzy_candidate": False,
            "fuzzy": {"hit": False, "chunk_count": 0, "hit_count": 0, "hit_rate": 0.0},
        }
    strict_match = len(strict_quote) >= 6 and strict_quote in strict_paper
    loose_match = len(loose_quote) >= 6 and loose_quote in loose_paper
    fuzzy = fuzzy_candidate(quote, paper_text)
    if strict_match:
        status, method = "strict", "strict"
    elif loose_match:
        status, method = "loose", "loose_normalized"
    elif fuzzy["hit"]:
        status, method = "fuzzy_candidate", "fuzzy_candidate_search"
    else:
        status, method = "ungrounded", "none"
    return {
        "status": status,
        "method": method,
        "strict_match": strict_match,
        "loose_match": loose_match,
        "fuzzy_candidate": fuzzy["hit"],
        "fuzzy": fuzzy,
    }


def build_queue(rows: Iterable[Mapping[str, Any]], parse_cache: Path) -> list[Dict[str, Any]]:
    queue: list[Dict[str, Any]] = []
    for row in rows:
        paper_id = str(row.get("paper_id") or "")
        quote = quote_from_row(row)
        paper_text = load_paper_text(parse_cache, paper_id)
        classification = classify_evidence(quote, paper_text)
        status = classification["status"]
        queue.append(
            {
                "queue_id": f"evidence-{row.get('sample_id')}",
                "sample_id": row.get("sample_id"),
                "paper_id": paper_id,
                "split": row.get("split"),
                "dimension": row.get("dimension"),
                "issue_type": row.get("issue_type"),
                "decision": row.get("decision"),
                "severity": row.get("severity"),
                "evidence_quote_raw": quote,
                "evidence_quote_normalized": normalize(quote),
                "evidence_quote_loose_normalized": loose_normalize(quote),
                "paper_text_available": bool(paper_text),
                "evidence_status_auto": status,
                "evidence_method_auto": classification["method"],
                "strict_match": classification["strict_match"],
                "loose_match": classification["loose_match"],
                "fuzzy_candidate": classification["fuzzy_candidate"],
                "fuzzy_candidate_detail": classification["fuzzy"],
                "manual_status": "pending",
                "manual_evidence_quote": None,
                "manual_section": None,
                "manual_page": None,
                "manual_reviewer_id": None,
                "manual_notes": None,
                "manual_gold_status": "not_reviewed",
            }
        )
    return queue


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
        "--proxy",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/final_proxy_reference_282.jsonl"),
    )
    parser.add_argument("--parse-cache", type=Path, default=Path("outputs/annotations_full/parse-cache"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/annotations_full/human_reviews/evidence_span_review_queue.jsonl"),
    )
    args = parser.parse_args()
    rows = build_queue(read_jsonl(args.proxy), args.parse_cache)
    count = write_jsonl(args.output, rows)
    summary = {
        "records": count,
        "manual_status": "pending",
        "auto_status_counts": {
            status: sum(row["evidence_status_auto"] == status for row in rows)
            for status in ("strict", "loose", "fuzzy_candidate", "ungrounded", "missing")
        },
        "gold_status": "not_reviewed_until_human_evidence_span_confirmation",
        "test_rows_included": sum(row.get("split") == "test" for row in rows),
    }
    summary_path = args.output.with_name(args.output.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
