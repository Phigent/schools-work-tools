from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from ..core.errors import PipelineError
from ..core.util import normalize_text, sha256_file
from .ingest import DIM_ALIASES

UNDERSCORE_RE = re.compile(r"_{3,}")

REQUIRED = {
    "report": ["report_grade", "report_comment", "report_signature"],
    "worksheet": ["worksheet_scores", "worksheet_comment", "worksheet_signature"],
}

PROTECTED_MARKERS = ["学生签名", "诚信声明", "评分标准", "5S确认", "5S 确认"]


@dataclass
class AnchorMatch:
    kind: str
    level: str
    target: Any
    evidence: str


def para_text(paragraph: Paragraph) -> str:
    return paragraph.text or ""


def cell_text(cell: Any) -> str:
    return cell.text or ""


def row_text(row: Any) -> str:
    return "\n".join(cell_text(cell) for cell in row.cells)


def table_text(table: Table) -> str:
    return "\n".join(row_text(row) for row in table.rows)


def _paragraphs(doc: Document) -> list[Paragraph]:
    return list(doc.paragraphs)


def _find_report_grade_struct(doc: Document) -> Any | None:
    if not doc.tables:
        return None
    table = doc.tables[0]
    if len(table.rows) >= 9 and len(table.rows[8].cells) >= 2:
        label = cell_text(table.rows[8].cells[0])
        if "成绩" in normalize_text(label):
            return table.rows[8].cells[1]
    return None


def _find_report_grade_text(doc: Document) -> Any | None:
    for table in doc.tables:
        for row in table.rows:
            cells = row.cells
            for i, cell in enumerate(cells):
                if "成绩" not in normalize_text(cell_text(cell)):
                    continue
                for neighbor in cells[i + 1 :]:
                    text = cell_text(neighbor).strip()
                    if not text or UNDERSCORE_RE.search(text) or re.fullmatch(r"\d+(?:\.\d+)?", text):
                        return neighbor
    return None


def _find_report_grade_semantic(doc: Document) -> Any | None:
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if UNDERSCORE_RE.search(cell_text(cell)) and "成绩" in table_text(table):
                    return cell
    return None


def _find_comment(doc: Document, label: str) -> Paragraph | None:
    paras = _paragraphs(doc)
    for i, p in enumerate(paras):
        if label not in normalize_text(para_text(p)):
            continue
        for candidate in paras[i + 1 :]:
            text = candidate.text.strip()
            if not text or UNDERSCORE_RE.fullmatch(text):
                return candidate
            if text.endswith("：") or text.startswith("指导教师签名") or text.startswith("学生签名"):
                continue
            return candidate
        return None
    return None


def _find_signature(doc: Document, label: str) -> Paragraph | None:
    for p in _paragraphs(doc):
        text = normalize_text(para_text(p))
        if label in text:
            return p
    return None


def _is_score_table(table: Table) -> bool:
    if not table.rows:
        return False
    head = normalize_text(row_text(table.rows[0]))
    return "评价维度" in head and "得分" in head


def _find_scores_struct(doc: Document) -> Table | None:
    for table in doc.tables:
        if _is_score_table(table):
            labels = normalize_text(table_text(table))
            if all(normalize_text(cn) in labels for cn in DIM_ALIASES):
                return table
    return None


def _find_scores_text(doc: Document) -> Table | None:
    for table in doc.tables:
        if _is_score_table(table):
            return table
    return None


def _find_scores_semantic(doc: Document) -> Table | None:
    for table in doc.tables:
        text = normalize_text(table_text(table))
        if "合计" in text and "100" in text and "得分" in text:
            return table
    return None


def _first(result: Any, level: str, kind: str, evidence: str) -> AnchorMatch | None:
    if result is None:
        return None
    return AnchorMatch(kind=kind, level=level, target=result, evidence=evidence)


def find_anchor(doc: Document, kind: str) -> AnchorMatch:
    strategies: dict[str, list[tuple[str, Callable[[Document], Any]]]] = {
        "report_grade": [
            ("structural", _find_report_grade_struct),
            ("text", _find_report_grade_text),
            ("semantic", _find_report_grade_semantic),
        ],
        "report_comment": [
            ("text", lambda d: _find_comment(d, "教师评语")),
            ("semantic", lambda d: _find_comment(d, "评语")),
        ],
        "report_signature": [
            ("text", lambda d: _find_signature(d, "指导教师签名")),
            ("semantic", lambda d: _find_signature(d, "签名")),
        ],
        "worksheet_scores": [
            ("structural", _find_scores_struct),
            ("text", _find_scores_text),
            ("semantic", _find_scores_semantic),
        ],
        "worksheet_comment": [
            ("text", lambda d: _find_comment(d, "教师综合评语")),
            ("semantic", lambda d: _find_comment(d, "评语")),
        ],
        "worksheet_signature": [
            ("text", lambda d: _find_signature(d, "指导教师签名")),
            ("semantic", lambda d: _find_signature(d, "签名")),
        ],
    }
    if kind not in strategies:
        raise PipelineError(f"未知锚点类型: {kind}")
    for level, fn in strategies[kind]:
        result = fn(doc)
        match = _first(result, level, kind, f"{kind}:{level}")
        if match:
            return match
    raise PipelineError(f"锚点定位失败: {kind}", "ANCHOR_NOT_FOUND")


def validate_template(path: Path, doc_type: str) -> dict[str, Any]:
    doc = Document(str(path))
    found = {}
    for kind in REQUIRED[doc_type]:
        anchor = find_anchor(doc, kind)
        found[kind] = {"level": anchor.level, "evidence": anchor.evidence}
    return {
        "path": str(path),
        "sha256": sha256_file(path),
        "doc_type": doc_type,
        "anchors": found,
        "paragraphs": len(doc.paragraphs),
        "tables": len(doc.tables),
    }


def protected_hash(doc: Document) -> str:
    """Hash normalized text of protected areas in a canonical order."""
    chunks: list[str] = []
    paras = _paragraphs(doc)
    for i, p in enumerate(paras):
        text = para_text(p)
        if any(marker in normalize_text(text) for marker in PROTECTED_MARKERS):
            chunks.append(f"p{i}:{normalize_text(text)}")
    for t_i, table in enumerate(doc.tables):
        text = table_text(table)
        if any(marker in normalize_text(text) for marker in PROTECTED_MARKERS):
            chunks.append(f"t{t_i}:{normalize_text(text)}")
    import hashlib

    return hashlib.sha256("|".join(chunks).encode("utf-8")).hexdigest()
