from __future__ import annotations

import argparse

import pytest

from scripts.annotate_paper_corpus import select_rows as select_annotation_rows
from scripts.build_mentor_comment_dataset import select_rows as select_dataset_rows


ROWS = [
    {"paper_id": "train-1", "split": "train"},
    {"paper_id": "validation-1", "split": "validation"},
    {"paper_id": "test-1", "split": "test"},
]


def test_annotation_default_keeps_test_frozen() -> None:
    args = argparse.Namespace(paper_id=[], split=[], include_test=False, limit=None)
    assert [row["paper_id"] for row in select_annotation_rows(ROWS, args)] == ["train-1", "validation-1"]


def test_test_annotation_requires_explicit_unlock() -> None:
    args = argparse.Namespace(paper_id=[], split=["test"], include_test=False, limit=None)
    with pytest.raises(SystemExit, match="test split is frozen"):
        select_annotation_rows(ROWS, args)


def test_training_dataset_default_does_not_extract_test_labels() -> None:
    args = argparse.Namespace(paper_id=[], split=[], include_test_gold=False, limit=None)
    assert [row["paper_id"] for row in select_dataset_rows(ROWS, args)] == ["train-1", "validation-1"]
