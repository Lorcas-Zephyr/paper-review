import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from run_text_baselines import read_jsonl


def test_read_jsonl_preserves_unicode_line_separators(tmp_path: Path):
    path = tmp_path / "sample.jsonl"
    row = {"input": "第一段\u2028第二段\u2029第三段", "target": "评语"}
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")

    assert read_jsonl(path) == [row]
