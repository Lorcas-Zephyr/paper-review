"""Run leakage-safe text baselines and report what can be measured now.

The frozen test split is only read when ``--include-test`` is explicitly passed.
With historical free-text mentor comments, TF-IDF retrieval is a reproducible
baseline; SVM classification is provided for structured annotation fields when
human adjudicated labels exist. The script never treats AI labels as human gold.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.pipeline import Pipeline


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    # Iterate physical lines instead of ``str.splitlines()``.  Paper text can
    # contain Unicode line/paragraph separators (U+2028/U+2029) inside a JSON
    # string; splitlines() would incorrectly split those escaped-content lines.
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def retrieval_baseline(train: Sequence[Mapping[str, Any]], test: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if not train or not test:
        return {"status": "not_run", "reason": "train_or_test_is_empty"}
    vectorizer = TfidfVectorizer(max_features=80_000, ngram_range=(1, 2), min_df=1)
    train_matrix = vectorizer.fit_transform([normalize_text(str(row["input"])) for row in train])
    test_matrix = vectorizer.transform([normalize_text(str(row["input"])) for row in test])
    scores = test_matrix @ train_matrix.T
    nearest = np.asarray(scores.argmax(axis=1)).ravel()
    predictions = [str(train[index]["target"]) for index in nearest]
    exact = sum(normalize_text(pred) == normalize_text(str(row["target"])) for pred, row in zip(predictions, test))
    return {
        "status": "measured",
        "method": "tfidf_nearest_historical_comment",
        "test_records": len(test),
        "exact_match_rate": exact / len(test),
        "mean_predicted_chars": float(np.mean([len(value) for value in predictions])),
    }


def structured_svm_baseline(train: Sequence[Mapping[str, Any]], test: Sequence[Mapping[str, Any]], field: str) -> Dict[str, Any]:
    train = [row for row in train if row.get(field) not in (None, "")]
    test = [row for row in test if row.get(field) not in (None, "")]
    if len(set(str(row[field]) for row in train)) < 2 or not test:
        return {"status": "not_run", "field": field, "reason": "requires_human_adjudicated_labels"}
    model = Pipeline(
        [
            ("tfidf", TfidfVectorizer(max_features=80_000, ngram_range=(1, 2))),
            ("svm", LogisticRegression(max_iter=1000, class_weight="balanced")),
        ]
    )
    model.fit([str(row["input"]) for row in train], [str(row[field]) for row in train])
    expected = [str(row[field]) for row in test]
    predicted = model.predict([str(row["input"]) for row in test])
    return {
        "status": "measured",
        "field": field,
        "test_records": len(test),
        "accuracy": float(accuracy_score(expected, predicted)),
        "macro_f1": float(f1_score(expected, predicted, average="macro")),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=Path("outputs/mentor_dataset/train_baseline.jsonl"))
    parser.add_argument("--test", type=Path, default=Path("outputs/mentor_dataset/test_gold.jsonl"))
    parser.add_argument("--adjudicated-train", type=Path, help="human labels joined with paper input")
    parser.add_argument("--adjudicated-test", type=Path, help="frozen human labels for final metrics")
    parser.add_argument("--include-test", action="store_true", help="required to read test files")
    parser.add_argument("--output", type=Path, default=Path("outputs/experiments/text_baselines.json"))
    args = parser.parse_args()
    if args.test.name.startswith("test_") and not args.include_test:
        report = {"status": "blocked", "reason": "frozen test split requires --include-test"}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    train = read_jsonl(args.train)
    test = read_jsonl(args.test)
    report: Dict[str, Any] = {
        "data_policy": "paper-level split; test labels are final-metric-only",
        "tfidf_retrieval": retrieval_baseline(train, test),
        "svm_structured": {"status": "not_run", "reason": "human adjudicated labels not supplied"},
    }
    if args.adjudicated_train and args.adjudicated_test:
        report["svm_structured"] = {
            field: structured_svm_baseline(
                read_jsonl(args.adjudicated_train), read_jsonl(args.adjudicated_test), field
            )
            for field in ("dimension", "severity", "decision")
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
