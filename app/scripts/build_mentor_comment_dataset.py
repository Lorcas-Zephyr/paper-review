"""Build leakage-safe mentor-comment datasets from papers and historical reviews."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import sys
import traceback
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
ORCHESTRATOR_ROOT = APP_ROOT / "orchestrator"
if str(ORCHESTRATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATOR_ROOT))

from paper_dataset import load_manifest  # noqa: E402
from paper_annotation import (  # noqa: E402
    LocalPdfParser,
    atomic_write_json,
    compact_document,
    redact_personal_information,
    sha256_file,
    utc_now,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("papers/manifest.jsonl"))
    parser.add_argument("--papers-root", type=Path, default=Path("papers"))
    parser.add_argument("--annotation-dir", type=Path, default=Path("outputs/annotations/papers"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/mentor_dataset"))
    parser.add_argument("--paper-id", action="append", default=[])
    parser.add_argument("--split", choices=["train", "validation", "test"], action="append", default=[])
    parser.add_argument(
        "--include-test-gold",
        action="store_true",
        help="extract frozen test labels only during final metric computation",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--parser", choices=["auto", "mineru", "pymupdf"], default="auto")
    parser.add_argument("--max-paper-chars", type=int, default=50_000)
    parser.add_argument("--max-review-chars", type=int, default=12_000)
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    return parser.parse_args()


def select_rows(rows: Iterable[Mapping[str, Any]], args: argparse.Namespace) -> List[Dict[str, Any]]:
    paper_ids = set(args.paper_id)
    splits = set(args.split)
    if "test" in splits and not args.include_test_gold:
        raise SystemExit("test labels are frozen; add --include-test-gold only for final metrics")
    selected = [
        dict(row)
        for row in rows
        if (not paper_ids or str(row["paper_id"]) in paper_ids)
        and (not splits or str(row["split"]) in splits)
        and (args.include_test_gold or str(row["split"]) != "test")
    ]
    return selected[: args.limit] if args.limit is not None else selected


def load_ai_features(annotation_dir: Path, paper_id: str, expected_split: str) -> Optional[Dict[str, Any]]:
    path = annotation_dir / f"{paper_id}.json"
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if str(value.get("paper_id")) != paper_id or str(value.get("split")) != expected_split:
        return None
    return {
        "feature_provenance": "ai_generated",
        "prompt_version": value.get("prompt_version"),
        "issues": [
            {
                "dimension": record.get("dimension"),
                "issue_type": record.get("issue_type"),
                "severity": record.get("severity"),
                "decision": record.get("decision"),
                "evidence": record.get("evidence"),
                "suggestion": record.get("suggestion"),
            }
            for record in value.get("records", [])
        ],
    }


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count


def main() -> int:
    args = parse_args()
    if args.concurrency < 1:
        raise SystemExit("--concurrency must be at least 1")
    selected = select_rows(load_manifest(args.manifest), args)
    if not selected:
        raise SystemExit("no manifest rows matched the filters")
    parser = LocalPdfParser(args.output_dir / "parse-cache", mode=args.parser)
    sample_dir = args.output_dir / "samples"
    error_dir = args.output_dir / "errors"
    sample_dir.mkdir(parents=True, exist_ok=True)
    error_dir.mkdir(parents=True, exist_ok=True)

    def process(row: Mapping[str, Any]) -> Dict[str, Any]:
        paper_id = str(row["paper_id"])
        output_path = sample_dir / f"{paper_id}.json"
        if args.resume and output_path.is_file():
            existing = json.loads(output_path.read_text(encoding="utf-8"))
            if existing.get("manifest_sha256") == row.get("paper_sha256"):
                return {"paper_id": paper_id, "status": "skipped"}
        paper = parser.parse(
            args.papers_root / str(row["paper_path"]),
            f"{paper_id}-paper",
            resume=args.resume,
        )
        paper_text, paper_redactions = redact_personal_information(paper.text)
        paper_text = compact_document(paper_text, args.max_paper_chars)
        reviews: List[Dict[str, Any]] = []
        seen_targets: set[str] = set()
        for index, relative_path in enumerate(row.get("review_paths", []), 1):
            review_path = args.papers_root / str(relative_path)
            review = parser.parse(review_path, f"{paper_id}-review-{index:02d}", resume=args.resume)
            target, redactions = redact_personal_information(review.text)
            target = compact_document(target.strip(), args.max_review_chars)
            target_hash = hashlib.sha256(target.encode("utf-8")).hexdigest()
            if len(target) < 30 or target_hash in seen_targets:
                continue
            seen_targets.add(target_hash)
            reviews.append(
                {
                    "review_id": f"review-{index:02d}",
                    "target": target,
                    "target_sha256": target_hash,
                    "source_sha256": sha256_file(review_path),
                    "parser": review.parser,
                    "parser_status": review.parser_status,
                    "redaction_counts": redactions,
                }
            )
        if not reviews:
            raise RuntimeError("no usable historical mentor comments")
        sample = {
            "paper_id": paper_id,
            "split": row["split"],
            "manifest_sha256": row["paper_sha256"],
            "paper_text": paper_text,
            "paper_parser": paper.parser,
            "paper_parser_status": paper.parser_status,
            "paper_redaction_counts": paper_redactions,
            "reviews": reviews,
            "ai_features": load_ai_features(args.annotation_dir, paper_id, str(row["split"])),
            "created_at": utc_now(),
        }
        atomic_write_json(output_path, sample)
        return {"paper_id": paper_id, "status": "completed", "reviews": len(reviews)}

    outcomes: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = {executor.submit(process, row): row for row in selected}
        for future in concurrent.futures.as_completed(futures):
            row = futures[future]
            paper_id = str(row["paper_id"])
            try:
                outcome = future.result()
                outcomes.append(outcome)
                print(json.dumps(outcome, ensure_ascii=False), flush=True)
            except Exception as exc:
                error = {
                    "paper_id": paper_id,
                    "split": row.get("split"),
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                    "created_at": utc_now(),
                }
                atomic_write_json(error_dir / f"{paper_id}.json", error)
                outcomes.append(error)
                print(json.dumps({k: error[k] for k in ("paper_id", "status", "error")}, ensure_ascii=False), flush=True)

    baseline: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    enhanced: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    target_hash_splits: Dict[str, set[str]] = defaultdict(set)
    paper_counts: Counter[str] = Counter()
    selected_ids = {str(row["paper_id"]): str(row["split"]) for row in selected}
    for path in sorted(sample_dir.glob("*.json")):
        sample = json.loads(path.read_text(encoding="utf-8"))
        split = str(sample["split"])
        if sample.get("paper_id") not in selected_ids:
            continue
        if split == "test" and not args.include_test_gold:
            continue
        paper_counts[split] += 1
        for review in sample["reviews"]:
            row = {
                "sample_id": f"{sample['paper_id']}-{review['review_id']}",
                "paper_id": sample["paper_id"],
                "split": split,
                "input": sample["paper_text"],
                "target": review["target"],
                "target_sha256": review["target_sha256"],
                "paper_parser_status": sample["paper_parser_status"],
                "review_parser_status": review["parser_status"],
                "target_is_historical_review": True,
            }
            baseline[split].append(row)
            target_hash_splits[review["target_sha256"]].add(split)
            if sample.get("ai_features") is not None:
                enhanced_row = dict(row)
                enhanced_row["ai_features"] = sample["ai_features"]
                enhanced[split].append(enhanced_row)

    output_counts: Dict[str, int] = {}
    for split, rows in baseline.items():
        suffix = "gold" if split == "test" else "baseline"
        filename = f"{split}_{suffix}.jsonl"
        output_counts[filename] = write_jsonl(args.output_dir / filename, rows)
    for split, rows in enhanced.items():
        if split == "test":
            continue
        filename = f"{split}_enhanced_weak.jsonl"
        output_counts[filename] = write_jsonl(args.output_dir / filename, rows)

    manifest_rows = load_manifest(args.manifest)
    split_ids = {
        split: sorted(str(row["paper_id"]) for row in manifest_rows if row["split"] == split)
        for split in ("train", "validation", "test")
    }
    split_hashes = {
        split: hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()
        for split, ids in split_ids.items()
    }
    cross_split_duplicates = sorted(
        digest for digest, splits in target_hash_splits.items() if len(splits) > 1
    )
    summary = {
        "selected_papers": len(selected),
        "paper_counts": dict(paper_counts),
        "outputs": output_counts,
        "failed": sum(item["status"] == "failed" for item in outcomes),
        "split_policy": {
            "unit": "paper",
            "train_use": "training and training-only RAG/few-shot",
            "validation_use": "model and prompt selection only",
            "test_use": "final metrics only; labels remain frozen",
            "test_gold_unlocked": args.include_test_gold,
            "paper_id_hashes": split_hashes,
            "paper_counts": {split: len(ids) for split, ids in split_ids.items()},
        },
        "cross_split_exact_target_duplicates": cross_split_duplicates,
        "created_at": utc_now(),
    }
    atomic_write_json(args.output_dir / "dataset_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
