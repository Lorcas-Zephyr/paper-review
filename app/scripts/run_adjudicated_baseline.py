"""Run a weighted TF-IDF + LogisticRegression baseline on proxy/weak labels.

This experiment is deliberately validation-only: it evaluates the train and
validation exports produced by ``build_adjudicated_training_dataset.py`` and
rejects any row marked as ``test``. Labels are not mentor gold; the report
therefore names them as proxy/weak validation metrics.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Sequence

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.pipeline import Pipeline


FIELDS = ("dimension", "decision", "severity")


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


def target_value(row: Mapping[str, Any], field: str) -> str:
    target = row.get("target")
    if isinstance(target, Mapping):
        return str(target.get(field) or "").strip()
    return str(row.get(field) or "").strip()


def text_value(row: Mapping[str, Any]) -> str:
    # Use only paper text, not the dimension/issue fields embedded in `input`.
    text = str(row.get("paper_text_window") or "").strip()
    if text:
        return text
    return str(row.get("input") or "").strip()


def label_counts(rows: Iterable[Mapping[str, Any]], field: str) -> Dict[str, int]:
    return dict(Counter(target_value(row, field) for row in rows if target_value(row, field)))


def evaluate_field(
    train: Sequence[Mapping[str, Any]],
    validation: Sequence[Mapping[str, Any]],
    field: str,
    *,
    max_features: int,
) -> Dict[str, Any]:
    train_rows = [row for row in train if target_value(row, field)]
    validation_rows = [row for row in validation if target_value(row, field)]
    labels = sorted({target_value(row, field) for row in train_rows})
    if len(labels) < 2 or not validation_rows:
        return {
            "status": "not_run",
            "field": field,
            "reason": "requires_two_train_classes_and_validation_rows",
        }
    model = Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    max_features=max_features,
                    ngram_range=(1, 2),
                    min_df=1,
                    sublinear_tf=True,
                ),
            ),
            ("classifier", LogisticRegression(max_iter=500, class_weight="balanced")),
        ]
    )
    train_text = [text_value(row) for row in train_rows]
    train_labels = [target_value(row, field) for row in train_rows]
    sample_weights = [float(row.get("label_weight") or 1.0) for row in train_rows]
    model.fit(train_text, train_labels, classifier__sample_weight=sample_weights)
    validation_text = [text_value(row) for row in validation_rows]
    expected = [target_value(row, field) for row in validation_rows]
    predicted = model.predict(validation_text)
    return {
        "status": "measured",
        "field": field,
        "train_records": len(train_rows),
        "validation_records": len(validation_rows),
        "train_label_counts": label_counts(train_rows, field),
        "validation_label_counts": label_counts(validation_rows, field),
        "accuracy": float(accuracy_score(expected, predicted)),
        "macro_f1": float(f1_score(expected, predicted, labels=labels, average="macro", zero_division=0)),
        "weighted_train_label_sum": float(sum(sample_weights)),
        "features": max_features,
        "metric_scope": "proxy_and_ai_weak_validation_labels; not mentor_gold",
    }


def run_experiment(train: Sequence[Mapping[str, Any]], validation: Sequence[Mapping[str, Any]], *, max_features: int) -> Dict[str, Any]:
    if any(row.get("split") == "test" for row in list(train) + list(validation)):
        raise ValueError("test rows are frozen")
    return {
        "experiment": "weighted_tfidf_logistic_regression",
        "data_policy": "paper-level train/validation only; frozen test excluded",
        "train_records": len(train),
        "validation_records": len(validation),
        "label_sources": dict(Counter(str(row.get("label_source")) for row in train + validation)),
        "fields": {
            field: evaluate_field(train, validation, field, max_features=max_features)
            for field in FIELDS
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=Path("outputs/experiments/adjudicated_train.jsonl"))
    parser.add_argument("--validation", type=Path, default=Path("outputs/experiments/adjudicated_validation.jsonl"))
    parser.add_argument("--max-features", type=int, default=30000)
    parser.add_argument("--output", type=Path, default=Path("outputs/experiments/adjudicated_baseline.json"))
    args = parser.parse_args()
    if args.max_features < 100:
        raise SystemExit("--max-features must be at least 100")
    report = run_experiment(read_jsonl(args.train), read_jsonl(args.validation), max_features=args.max_features)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
