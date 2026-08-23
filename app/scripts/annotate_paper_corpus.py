"""Generate resumable AI annotations for the local paper corpus."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import traceback
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
ORCHESTRATOR_ROOT = APP_ROOT / "orchestrator"
if str(ORCHESTRATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATOR_ROOT))

from llm_config import get_deepseek_config  # noqa: E402
from paper_dataset import load_manifest  # noqa: E402
from paper_annotation import (  # noqa: E402
    DeepSeekJsonClient,
    LocalPdfParser,
    annotation_prompts,
    atomic_write_json,
    compact_document,
    flatten_annotation_documents,
    normalize_annotation_response,
    redact_personal_information,
    utc_now,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("papers/manifest.jsonl"))
    parser.add_argument("--papers-root", type=Path, default=Path("papers"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/annotations"))
    parser.add_argument("--paper-id", action="append", default=[], help="repeatable paper id filter")
    parser.add_argument("--split", choices=["train", "validation", "test"], action="append", default=[])
    parser.add_argument(
        "--include-test",
        action="store_true",
        help="unlock the frozen test split for the final evaluation run",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--parser", choices=["auto", "mineru", "pymupdf"], default="auto")
    parser.add_argument("--max-input-chars", type=int, default=70_000)
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    return parser.parse_args()


def select_rows(rows: Iterable[Mapping[str, Any]], args: argparse.Namespace) -> List[Dict[str, Any]]:
    paper_ids = set(args.paper_id)
    splits = set(args.split)
    if "test" in splits and not args.include_test:
        raise SystemExit("test split is frozen; add --include-test only for final evaluation")
    selected = [
        dict(row)
        for row in rows
        if (not paper_ids or str(row["paper_id"]) in paper_ids)
        and (not splits or str(row["split"]) in splits)
        and (args.include_test or str(row["split"]) != "test")
    ]
    return selected[: args.limit] if args.limit is not None else selected


def rebuild_outputs(output_dir: Path, *, include_test: bool = False) -> Dict[str, Any]:
    documents: List[Dict[str, Any]] = []
    for path in sorted((output_dir / "papers").glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not include_test and document.get("split") == "test":
            continue
        documents.append(document)
    records = flatten_annotation_documents(documents)
    jsonl_path = output_dir / "ai_generated.jsonl"
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {
        "paper_count": len(documents),
        "record_count": len(records),
        "splits": dict(Counter(str(item.get("split")) for item in documents)),
        "parsers": dict(Counter(str(item.get("parser", {}).get("engine")) for item in documents)),
    }


def main() -> int:
    args = parse_args()
    if args.concurrency < 1:
        raise SystemExit("--concurrency must be at least 1")
    if args.retries < 1:
        raise SystemExit("--retries must be at least 1")
    rows = select_rows(load_manifest(args.manifest), args)
    if not rows:
        raise SystemExit("no manifest rows matched the filters")
    config = get_deepseek_config(require_key=True)
    parser = LocalPdfParser(args.output_dir / "parse-cache", mode=args.parser)
    client = DeepSeekJsonClient(config, retries=args.retries)
    (args.output_dir / "papers").mkdir(parents=True, exist_ok=True)
    (args.output_dir / "errors").mkdir(parents=True, exist_ok=True)

    def process(row: Mapping[str, Any]) -> Dict[str, Any]:
        paper_id = str(row["paper_id"])
        result_path = args.output_dir / "papers" / f"{paper_id}.json"
        if args.resume and result_path.is_file():
            existing = json.loads(result_path.read_text(encoding="utf-8"))
            if existing.get("parser", {}).get("source_sha256") == row.get("paper_sha256"):
                return {"paper_id": paper_id, "status": "skipped"}
        source_path = args.papers_root / str(row["paper_path"])
        parsed = parser.parse(source_path, f"{paper_id}-paper", resume=args.resume)
        redacted, redaction_counts = redact_personal_information(parsed.text)
        excerpt = compact_document(redacted, args.max_input_chars)
        system_prompt, user_prompt = annotation_prompts(paper_id, excerpt)
        response = client.complete(system_prompt, user_prompt)
        result = normalize_annotation_response(
            paper_id=paper_id,
            paper_text=excerpt,
            response=response,
            model_id=config.model,
            parser=parsed,
            redaction_counts=redaction_counts,
        )
        result["split"] = row["split"]
        result["manifest_sha256"] = row["paper_sha256"]
        atomic_write_json(result_path, result)
        # A retry may have succeeded after an earlier transient failure.
        # Remove the stale queue entry so the run summary reflects current state.
        (args.output_dir / "errors" / f"{paper_id}.json").unlink(missing_ok=True)
        return {"paper_id": paper_id, "status": "completed", "records": len(result["records"])}

    outcomes: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        future_rows = {executor.submit(process, row): row for row in rows}
        for future in concurrent.futures.as_completed(future_rows):
            row = future_rows[future]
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
                atomic_write_json(args.output_dir / "errors" / f"{paper_id}.json", error)
                outcomes.append(error)
                print(json.dumps({k: error[k] for k in ("paper_id", "status", "error")}, ensure_ascii=False), flush=True)

    corpus_summary = rebuild_outputs(args.output_dir, include_test=args.include_test)
    run_summary = {
        "started_papers": len(rows),
        "completed": sum(item["status"] == "completed" for item in outcomes),
        "skipped": sum(item["status"] == "skipped" for item in outcomes),
        "failed": sum(item["status"] == "failed" for item in outcomes),
        "model_id": config.model,
        "parser_mode": args.parser,
        "max_input_chars": args.max_input_chars,
        "test_split_unlocked": args.include_test,
        "corpus": corpus_summary,
        "created_at": utc_now(),
    }
    atomic_write_json(args.output_dir / "run_summary.json", run_summary)
    print(json.dumps(run_summary, ensure_ascii=False, indent=2))
    return 1 if run_summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
