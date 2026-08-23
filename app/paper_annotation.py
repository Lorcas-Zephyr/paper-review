"""Reusable local parsing and AI annotation utilities for the paper corpus."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

import requests

from llm_config import DeepSeekConfig, get_deepseek_config


PROMPT_VERSION = "paper-annotation-v1.0"
ANNOTATION_VERSION = "1.0"
DIMENSIONS = {
    "logic.argument",
    "experiment.validity",
    "experiment.reproducibility",
    "citation.authenticity",
    "citation.relevance",
    "format.structure",
    "writing.academic",
    "overall.quality",
}
SEVERITIES = {"critical", "major", "minor", "pass"}
DECISIONS = {"accept", "modify", "reject", "unsure"}
BANNED_MENTOR_PHRASES = (
    "AI报告",
    "AI 报告",
    "审计组",
    "审计智能体",
    "模型检测到",
    "模型认为",
)

_MINERU_LOCK = threading.Lock()


class NonRetryableProviderError(RuntimeError):
    """Provider rejected the request; retrying would only repeat the failure."""


@dataclass(frozen=True)
class ParsedDocument:
    source_path: str
    source_sha256: str
    parser: str
    parser_status: str
    text: str
    page_count: Optional[int]
    warnings: List[str]
    created_at: str

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def redact_personal_information(text: str) -> tuple[str, Dict[str, int]]:
    """Redact common identity fields while leaving academic evidence intact."""
    substitutions = {
        "email": (r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[EMAIL]"),
        "phone": (r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)", "[PHONE]"),
        "student_id": (
            r"(?im)((?:学号|学生编号|student\s*id)\s*[:：]?\s*)[A-Za-z0-9_-]{6,24}",
            r"\1[STUDENT_ID]",
        ),
        "named_identity": (
            r"(?im)((?:作者|研究生|学生姓名|姓名|导师|指导教师)\s*[:：]\s*)[^\s，,；;]{2,20}",
            r"\1[REDACTED]",
        ),
    }
    counts: Dict[str, int] = {}
    result = text
    for name, (pattern, replacement) in substitutions.items():
        result, count = re.subn(pattern, replacement, result)
        counts[name] = count
    return result, counts


def compact_document(text: str, max_chars: int) -> str:
    """Bound the request while sampling the whole document deterministically."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    marker = "\n\n[中间内容按等距窗口抽样]\n\n"
    head_size = int(max_chars * 0.38)
    tail_size = int(max_chars * 0.22)
    marker_count = 5
    body_budget = max_chars - head_size - tail_size - len(marker) * marker_count
    middle = text[head_size : len(text) - tail_size]
    window_count = 4
    window_size = max(1, body_budget // window_count)
    windows: List[str] = []
    for index in range(window_count):
        center = int((index + 1) * len(middle) / (window_count + 1))
        start = max(0, center - window_size // 2)
        windows.append(middle[start : start + window_size])
    return text[:head_size] + marker + marker.join(windows) + marker + text[-tail_size:]


class LocalPdfParser:
    """Cache-first PDF parser with local MinerU and an explicit PyMuPDF fallback."""

    def __init__(self, cache_dir: Path, mode: str = "auto") -> None:
        if mode not in {"auto", "mineru", "pymupdf"}:
            raise ValueError("parser mode must be auto, mineru, or pymupdf")
        self.cache_dir = cache_dir
        self.mode = mode

    def parse(self, path: Path, cache_key: str, *, resume: bool = True) -> ParsedDocument:
        path = path.resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        cache_path = self.cache_dir / f"{cache_key}.json"
        digest = sha256_file(path)
        if resume and cache_path.is_file():
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("source_sha256") == digest and cached.get("text", "").strip():
                return ParsedDocument(**cached)

        warnings: List[str] = []
        if self.mode in {"auto", "mineru"}:
            try:
                parsed = self._parse_mineru(path, digest)
                atomic_write_json(cache_path, parsed.as_dict())
                return parsed
            except Exception as exc:
                warnings.append(f"mineru_failed:{type(exc).__name__}:{exc}")
                if self.mode == "mineru":
                    raise

        parsed = self._parse_pymupdf(path, digest, warnings)
        atomic_write_json(cache_path, parsed.as_dict())
        return parsed

    def _parse_mineru(self, path: Path, digest: str) -> ParsedDocument:
        from local_model_config import enable_offline_model_mode

        enable_offline_model_mode()
        from mineru.cli.common import do_parse

        work_dir = self.cache_dir / "mineru-work" / digest[:16]
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            with _MINERU_LOCK, path.open("rb") as pdf_file:
                do_parse(
                    output_dir=str(work_dir),
                    pdf_file_names=[path.name],
                    pdf_bytes_list=[pdf_file.read()],
                    p_lang_list=["ch"],
                    backend="pipeline",
                    parse_method="auto",
                    formula_enable=True,
                    table_enable=True,
                )
            markdown_files = sorted(work_dir.rglob("*.md"), key=lambda item: item.stat().st_size)
            if not markdown_files:
                raise RuntimeError("MinerU produced no Markdown")
            text = markdown_files[-1].read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                raise RuntimeError("MinerU produced empty Markdown")
            return ParsedDocument(
                source_path=str(path),
                source_sha256=digest,
                parser="mineru-local-pipeline",
                parser_status="ok",
                text=text,
                page_count=_page_count(path),
                warnings=[],
                created_at=utc_now(),
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def _parse_pymupdf(path: Path, digest: str, warnings: Sequence[str]) -> ParsedDocument:
        import pymupdf

        page_text: List[str] = []
        with pymupdf.open(path) as document:
            page_count = document.page_count
            for index, page in enumerate(document):
                content = page.get_text("text", sort=True).strip()
                page_text.append(f"\n\n<!-- page:{index + 1} -->\n\n{content}")
        text = "".join(page_text).strip()
        if not text:
            raise RuntimeError("PyMuPDF extracted no text")
        return ParsedDocument(
            source_path=str(path),
            source_sha256=digest,
            parser="pymupdf-fallback" if warnings else "pymupdf",
            parser_status="fallback" if warnings else "ok",
            text=text,
            page_count=page_count,
            warnings=list(warnings),
            created_at=utc_now(),
        )


def _page_count(path: Path) -> Optional[int]:
    try:
        import pymupdf

        with pymupdf.open(path) as document:
            return document.page_count
    except Exception:
        return None


class DeepSeekJsonClient:
    def __init__(self, config: Optional[DeepSeekConfig] = None, *, retries: int = 4) -> None:
        self.config = config or get_deepseek_config(require_key=True)
        self.retries = retries

    def complete(self, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        if self.config.json_mode:
            payload["response_format"] = {"type": "json_object"}
        payload.update(self.config.request_options())
        last_error: Optional[Exception] = None
        for attempt in range(self.retries):
            try:
                response = requests.post(
                    self.config.chat_completions_url,
                    headers={
                        "Authorization": f"Bearer {self.config.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.config.timeout_seconds,
                )
                if response.status_code in {401, 402, 403}:
                    raise NonRetryableProviderError(
                        f"non-retryable HTTP {response.status_code}: {response.text[:300]}"
                    )
                if response.status_code in {408, 409, 429} or response.status_code >= 500:
                    raise RuntimeError(f"retryable HTTP {response.status_code}: {response.text[:300]}")
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
                return _parse_json_object(content)
            except NonRetryableProviderError:
                raise
            except (requests.RequestException, RuntimeError, KeyError, IndexError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(min(2**attempt, 8))
        raise RuntimeError(f"DeepSeek request failed after {self.retries} attempts: {last_error}")


def _parse_json_object(content: str) -> Dict[str, Any]:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.IGNORECASE)
        content = re.sub(r"\s*```$", "", content)
    try:
        value = json.loads(content)
    except json.JSONDecodeError as strict_error:
        # DeepSeek occasionally truncates a long JSON response or omits a
        # quote. Repair locally before spending another paid request.
        try:
            from json_repair import repair_json

            value = repair_json(content, return_objects=True)
        except Exception:
            raise strict_error
    if not isinstance(value, dict):
        raise ValueError("model response must be a JSON object")
    return value


def annotation_prompts(paper_id: str, paper_text: str) -> tuple[str, str]:
    system_prompt = """你是软件工程硕士论文的资深导师。你必须只评价论文原文，不评价AI报告、审计流程或模型输出。
只输出一个JSON对象，不要输出Markdown。所有判断都必须有论文原文中的最小充分证据；无法确认时使用decision=unsure，严禁编造页码、数据、引用或实验。
导师评语需要整合主要问题，先概括论文工作和优点，再说明对结论可信度影响最大的缺陷，最后给出按优先级可执行的修改路径。
导师评语中禁止出现“AI报告”“审计组”“审计智能体”“模型检测到”“模型认为”等表述。"""
    user_prompt = f"""论文编号：{paper_id}

请按以下JSON结构评价论文：
{{
  "paper_summary": "对研究问题、方法和结果的客观概括",
  "mentor_comment": "导师直接对论文给出的综合评语",
  "overall_confidence": 0.0,
  "issues": [
    {{
      "dimension": "logic.argument|experiment.validity|experiment.reproducibility|citation.authenticity|citation.relevance|format.structure|writing.academic|overall.quality",
      "issue_type": "英文小写下划线编码",
      "decision": "accept|modify|reject|unsure",
      "severity": "critical|major|minor|pass",
      "score": 0,
      "evidence": {{"section": null, "page": null, "quote": "论文原文连续片段"}},
      "rationale": "证据如何支持判断",
      "suggestion": "改什么、在哪里改、达到什么条件",
      "model_confidence": 0.0
    }}
  ]
}}

要求：
1. issues通常为3-10条，单条只表达一个可裁决问题；没有缺陷的维度可以给pass，但也要提供正向证据。
2. evidence.quote必须逐字来自下方论文文本，长度10-500字；页面不确定时填null。
3. 不能仅凭参考文献标题断言引用造假；无法外部核验时用unsure。
4. suggestion必须具体，避免“进一步完善”“加强分析”等空话。

论文文本开始：
<paper>
{paper_text}
</paper>
论文文本结束。"""
    return system_prompt, user_prompt


def normalize_annotation_response(
    *,
    paper_id: str,
    paper_text: str,
    response: Mapping[str, Any],
    model_id: str,
    parser: ParsedDocument,
    redaction_counts: Mapping[str, int],
) -> Dict[str, Any]:
    mentor_comment = str(response.get("mentor_comment", "")).strip()
    if not mentor_comment:
        raise ValueError("model response has no mentor_comment")
    if any(phrase in mentor_comment for phrase in BANNED_MENTOR_PHRASES):
        raise ValueError("mentor_comment evaluates the AI process instead of the paper")
    raw_issues = response.get("issues")
    if not isinstance(raw_issues, list) or not raw_issues:
        raise ValueError("model response has no issues")

    records: List[Dict[str, Any]] = []
    for index, raw in enumerate(raw_issues, 1):
        if not isinstance(raw, Mapping):
            continue
        dimension = str(raw.get("dimension", "overall.quality"))
        severity = str(raw.get("severity", "minor"))
        decision = str(raw.get("decision", "unsure"))
        if dimension not in DIMENSIONS:
            dimension = "overall.quality"
        if severity not in SEVERITIES:
            severity = "minor"
        if decision not in DECISIONS:
            decision = "unsure"
        issue_type = re.sub(r"[^a-z0-9_]+", "_", str(raw.get("issue_type", "unspecified_issue")).lower()).strip("_")
        if len(issue_type) < 2:
            issue_type = "unspecified_issue"
        issue_type = issue_type[:80]
        evidence = raw.get("evidence") if isinstance(raw.get("evidence"), Mapping) else {}
        quote = str(evidence.get("quote", "")).strip()[:5000]
        if not quote:
            continue
        grounded = _quote_is_grounded(quote, paper_text)
        confidence = _bounded_float(raw.get("model_confidence"), 0.5, 0.0, 1.0)
        if not grounded:
            decision = "unsure"
            confidence = min(confidence, 0.4)
        page = evidence.get("page")
        if not isinstance(page, int) or page < 1 or (parser.page_count and page > parser.page_count):
            page = None
        score = raw.get("score")
        score_value = _bounded_float(score, 50.0, 0.0, 100.0) if score is not None else None
        records.append(
            {
                "sample_id": f"{paper_id}-ai-{index:04d}",
                "paper_id": paper_id,
                "review_id": None,
                "review_alignment": None,
                "annotation_mode": "ai_generated",
                "dimension": dimension,
                "issue_type": issue_type,
                "decision": decision,
                "severity": severity,
                "score": score_value,
                "evidence": {
                    "section": str(evidence.get("section"))[:200] if evidence.get("section") else None,
                    "page": page,
                    "quote": quote,
                    "start": None,
                    "end": None,
                    "bbox": None,
                },
                "rationale": str(raw.get("rationale", "")).strip()[:5000] or None,
                "suggestion": str(raw.get("suggestion", "")).strip()[:5000] or None,
                "mentor_comment": mentor_comment[:10000],
                "model_id": model_id,
                "prompt_version": PROMPT_VERSION,
                "model_confidence": confidence,
                "annotator_id": "model-deepseek",
                "adjudicator_id": None,
                "annotation_version": ANNOTATION_VERSION,
                "review_status": "ai_generated",
                "adjudication_reason": None if grounded else "evidence_quote_not_found_in_input_excerpt",
                "created_at": utc_now(),
            }
        )
    if not records:
        raise ValueError("model response has no usable issue records")
    return {
        "paper_id": paper_id,
        "split": None,
        "paper_summary": str(response.get("paper_summary", "")).strip()[:10000],
        "mentor_comment": mentor_comment[:10000],
        "overall_confidence": _bounded_float(response.get("overall_confidence"), 0.5, 0.0, 1.0),
        "model_id": model_id,
        "prompt_version": PROMPT_VERSION,
        "annotation_version": ANNOTATION_VERSION,
        "parser": {
            "engine": parser.parser,
            "status": parser.parser_status,
            "source_sha256": parser.source_sha256,
            "page_count": parser.page_count,
            "warnings": parser.warnings,
        },
        "redaction_counts": dict(redaction_counts),
        "input_chars": len(paper_text),
        "records": records,
        "created_at": utc_now(),
    }


def _bounded_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return min(maximum, max(minimum, number))


def _quote_is_grounded(quote: str, paper_text: str) -> bool:
    normalize = lambda value: re.sub(r"\s+", "", value).replace("[REDACTED]", "")
    normalized_quote = normalize(quote)
    return len(normalized_quote) >= 6 and normalized_quote in normalize(paper_text)


def flatten_annotation_documents(documents: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for document in documents:
        for record in document.get("records", []):
            row = dict(record)
            row["split"] = document.get("split")
            records.append(row)
    return records
