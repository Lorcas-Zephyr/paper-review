"""Run a weighted TF-IDF + LogisticRegression baseline on proxy/weak labels.

This experiment is deliberately validation-only: it evaluates the train and
validation exports produced by ``build_adjudicated_training_dataset.py`` and
rejects any row marked as ``test``. Labels are not mentor gold; the report
therefore names them as proxy/weak validation metrics.
"""

from __future__ import annotations

import argparse
import json
import re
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


def rule_feature_text(text: str) -> str:
    """Append deterministic review-standard tokens to a paper text window."""
    normalized = re.sub(r"\s+", " ", text or "")
    tokens: list[str] = []
    chapter_numbers = re.findall(r"(?m)(?<!\d)([1-6])(?:\s|、|\.)+(?:绪论|引言|实验|系统|模型|结论|总结)", normalized)
    if chapter_numbers:
        tokens.append(f"RULE_CHAPTER_COUNT_{len(set(chapter_numbers))}")
    if re.search(r"摘要|abstract", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_ABSTRACT")
    if re.search(r"参考文献|references", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_REFERENCES")
    reference_numbers = re.findall(r"(?:^|\n)\s*\[(\d{1,3})\]", text)
    if reference_numbers:
        reference_count = max(int(value) for value in reference_numbers)
        tokens.append(f"RULE_REFERENCE_BIN_{min(reference_count // 20, 10) * 20}")
        if reference_count >= 60:
            tokens.append("RULE_REFERENCE_AT_LEAST_60")
    if re.search(r"伪代码|算法\s*\d|algorithm\s*\d", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_PSEUDOCODE")
    if re.search(r"公式|式\s*[（(]?\d|equation", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_FORMULA")
    if re.search(r"表\s*\d|图\s*\d|table\s*\d|figure\s*\d", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_FIGURE_OR_TABLE")
    if re.search(r"随机种子|random seed|重复实验|重复次数|standard deviation|标准差", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_REPRODUCIBILITY_DETAIL")
    if re.search(r"对比|baseline|state[- ]of[- ]the[- ]art|现有方法", normalized, flags=re.IGNORECASE):
        tokens.append("RULE_HAS_COMPARISON")
    return " ".join(tokens)


def structural_feature_text(text: str) -> str:
    """Encode section, citation, page and reproducibility counts as tokens."""
    normalized = re.sub(r"\s+", " ", text or "")
    tokens: list[str] = []
    section_count = len(re.findall(r"(?m)^\s*(?:#{1,6}\s+|\d+(?:\.\d+){0,3}\s+)\S+", text or ""))
    tokens.append(f"STRUCT_SECTION_BIN_{min(section_count // 5, 20) * 5}")
    page_count = len(re.findall(r"<!--\s*page:\d+\s*-->", text or "", flags=re.IGNORECASE))
    if page_count:
        tokens.append(f"STRUCT_PAGE_BIN_{min(page_count // 10, 20) * 10}")
    reference_numbers = [int(value) for value in re.findall(r"(?:^|\n)\s*\[(\d{1,3})\]", text or "")]
    if reference_numbers:
        tokens.append(f"STRUCT_REFERENCE_BIN_{min(max(reference_numbers) // 20, 10) * 20}")
    year_mentions = re.findall(r"\b(19\d{2}|20\d{2})\b", normalized)
    tokens.append(f"STRUCT_YEAR_MENTION_BIN_{min(len(year_mentions) // 10, 20) * 10}")
    table_count = len(re.findall(r"(?:表|table)\s*[-\d一二三四五六七八九十]+", normalized, flags=re.IGNORECASE))
    figure_count = len(re.findall(r"(?:图|figure)\s*[-\d一二三四五六七八九十]+", normalized, flags=re.IGNORECASE))
    tokens.append(f"STRUCT_TABLE_BIN_{min(table_count, 20)}")
    tokens.append(f"STRUCT_FIGURE_BIN_{min(figure_count, 20)}")
    for token, pattern in {
        "STRUCT_HAS_PSEUDOCODE": r"伪代码|算法\s*\d|algorithm\s*\d",
        "STRUCT_HAS_FORMAL_MODEL": r"数学模型|形式化|状态机|复杂度|目标函数|约束条件",
        "STRUCT_HAS_BASELINE": r"对比实验|基线|baseline|现有方法|state[- ]of[- ]the[- ]art",
        "STRUCT_HAS_REPRODUCIBILITY": r"随机种子|random seed|重复实验|重复次数|标准差|standard deviation|超参数",
        "STRUCT_HAS_DATASET": r"数据集|dataset|样本量|训练集|测试集|验证集",
    }.items():
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            tokens.append(token)
    return " ".join(tokens)


def text_value(
    row: Mapping[str, Any],
    *,
    use_rule_features: bool = False,
    use_structural_features: bool = False,
) -> str:
    # Use only paper text, not the dimension/issue fields embedded in `input`.
    text = str(row.get("paper_text_window") or "").strip()
    if text:
        base = text
    else:
        base = str(row.get("input") or "").strip()
    features: list[str] = []
    if use_rule_features:
        features.append(rule_feature_text(base))
    if use_structural_features:
        features.append(structural_feature_text(base))
    return f"{base}\n{' '.join(features)}" if features else base


def label_counts(rows: Iterable[Mapping[str, Any]], field: str) -> Dict[str, int]:
    return dict(Counter(target_value(row, field) for row in rows if target_value(row, field)))


def evaluate_field(
    train: Sequence[Mapping[str, Any]],
    validation: Sequence[Mapping[str, Any]],
    field: str,
    *,
    max_features: int,
    use_rule_features: bool = False,
    use_structural_features: bool = False,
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
    train_text = [
        text_value(row, use_rule_features=use_rule_features, use_structural_features=use_structural_features)
        for row in train_rows
    ]
    train_labels = [target_value(row, field) for row in train_rows]
    sample_weights = [float(row.get("label_weight") or 1.0) for row in train_rows]
    model.fit(train_text, train_labels, classifier__sample_weight=sample_weights)
    validation_text = [
        text_value(row, use_rule_features=use_rule_features, use_structural_features=use_structural_features)
        for row in validation_rows
    ]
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
        "feature_mode": feature_mode(use_rule_features, use_structural_features),
        "metric_scope": "proxy_and_ai_weak_validation_labels; not mentor_gold",
    }


def feature_mode(use_rule_features: bool, use_structural_features: bool) -> str:
    if use_rule_features and use_structural_features:
        return "paper_text_plus_review_rules_and_structure"
    if use_structural_features:
        return "paper_text_plus_structure"
    if use_rule_features:
        return "paper_text_plus_review_rules"
    return "paper_text_only"


def run_experiment(
    train: Sequence[Mapping[str, Any]],
    validation: Sequence[Mapping[str, Any]],
    *,
    max_features: int,
    use_rule_features: bool = False,
    use_structural_features: bool = False,
) -> Dict[str, Any]:
    if any(row.get("split") == "test" for row in list(train) + list(validation)):
        raise ValueError("test rows are frozen")
    return {
        "experiment": "weighted_tfidf_logistic_regression",
        "data_policy": "paper-level train/validation only; frozen test excluded",
        "train_records": len(train),
        "validation_records": len(validation),
        "label_sources": dict(Counter(str(row.get("label_source")) for row in train + validation)),
        "feature_mode": feature_mode(use_rule_features, use_structural_features),
        "fields": {
            field: evaluate_field(
                train,
                validation,
                field,
                max_features=max_features,
                use_rule_features=use_rule_features,
                use_structural_features=use_structural_features,
            )
            for field in FIELDS
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=Path("outputs/experiments/adjudicated_train.jsonl"))
    parser.add_argument("--validation", type=Path, default=Path("outputs/experiments/adjudicated_validation.jsonl"))
    parser.add_argument("--max-features", type=int, default=30000)
    parser.add_argument("--rule-features", action="store_true", help="append deterministic review-standard tokens")
    parser.add_argument("--structural-features", action="store_true", help="append section/citation/table structure tokens")
    parser.add_argument("--output", type=Path, default=Path("outputs/experiments/adjudicated_baseline.json"))
    args = parser.parse_args()
    if args.max_features < 100:
        raise SystemExit("--max-features must be at least 100")
    report = run_experiment(
        read_jsonl(args.train),
        read_jsonl(args.validation),
        max_features=args.max_features,
        use_rule_features=args.rule_features,
        use_structural_features=args.structural_features,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
