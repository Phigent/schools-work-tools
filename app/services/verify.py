from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import RGBColor

from ..core.util import normalize_text
from .ingest import DIM_ALIASES
from .templates import protected_hash
from .writeback import CN_TO_KEY, _fmt, find_anchor

RED = RGBColor(255, 0, 0)


def fingerprint(doc: Document) -> dict[str, Any]:
    return {
        "paragraphs": len(doc.paragraphs),
        "tables": len(doc.tables),
        "table_shape": [[len(t.rows), len(t.columns)] for t in doc.tables],
    }


def _is_red(run: Any) -> bool:
    try:
        return run.font.color.rgb == RED
    except Exception:
        return False


def _has_red_text(paragraph_or_cell: Any, expected: str) -> bool:
    runs = []
    if hasattr(paragraph_or_cell, "runs"):
        runs = list(paragraph_or_cell.runs)
    elif hasattr(paragraph_or_cell, "paragraphs"):
        runs = [r for p in paragraph_or_cell.paragraphs for r in p.runs]
    joined = "".join(r.text or "" for r in runs)
    return expected in joined and any(_is_red(r) for r in runs if expected in (r.text or ""))


def verify_copy(
    src: Path,
    out: Path,
    doc_type: str,
    expected: dict[str, Any],
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    options = options or {}
    reasons: list[str] = []
    checks: dict[str, Any] = {}

    source_doc = Document(str(src))
    out_doc = Document(str(out))

    checks["structure"] = fingerprint(source_doc) == fingerprint(out_doc)
    if not checks["structure"]:
        reasons.append("段落或表格结构发生变化")

    checks["protected"] = protected_hash(source_doc) == protected_hash(out_doc)
    if not checks["protected"]:
        reasons.append("禁改区文本哈希不一致")

    total = _fmt(expected.get("normalized_total"))
    comment = str(expected.get("comment") or "")
    if doc_type == "report":
        grade_ok = _has_red_text(find_anchor(out_doc, "report_grade").target, total)
        comment_ok = _has_red_text(find_anchor(out_doc, "report_comment").target, comment[:20])
        checks["grade"] = grade_ok
        checks["comment"] = comment_ok
        if not grade_ok:
            reasons.append("总成绩未以红字写入")
        if not comment_ok:
            reasons.append("教师评语未以红字写入")
    else:
        table = find_anchor(out_doc, "worksheet_scores").target
        col = None
        for i, cell in enumerate(table.rows[0].cells):
            if "得分" in normalize_text(cell.text or ""):
                col = i
                break
        if col is None:
            checks["scores"] = False
            reasons.append("得分列缺失")
        else:
            ok = True
            for row in table.rows[1:]:
                label = normalize_text(row.cells[0].text or "")
                key = CN_TO_KEY.get(label)
                if key:
                    want = _fmt(expected["dims"].get(key))
                elif "合计" in label:
                    want = total
                else:
                    continue
                if not _has_red_text(row.cells[col], want):
                    ok = False
                    break
            checks["scores"] = ok
            if not ok:
                reasons.append("分项得分或合计未以红字写入")
        checks["comment"] = _has_red_text(find_anchor(out_doc, "worksheet_comment").target, comment[:20])
        if not checks["comment"]:
            reasons.append("综合评语未以红字写入")

    if options.get("write_signature", True):
        checks["signature"] = len(out_doc.inline_shapes) > len(source_doc.inline_shapes)
        if not checks["signature"]:
            reasons.append("签名图未插入")

    checks["visual_review"] = "pending"
    passed = all(v is True for k, v in checks.items() if k != "visual_review") and not reasons
    return {
        "passed": passed,
        "checks": checks,
        "reasons": reasons,
        "visual_review": "pending",
    }


def preview_diff(src: Path, out: Path, doc_type: str) -> dict[str, Any]:
    source_doc = Document(str(src))
    out_doc = Document(str(out))
    kinds = ["report_grade", "report_comment"] if doc_type == "report" else ["worksheet_scores", "worksheet_comment"]
    diffs = []
    for kind in kinds:
        before = find_anchor(source_doc, kind)
        after = find_anchor(out_doc, kind)
        before_text = before.target.text if hasattr(before.target, "text") else str(before.target)
        after_text = after.target.text if hasattr(after.target, "text") else str(after.target)
        diffs.append(
            {
                "anchor": kind,
                "level": after.level,
                "before": before_text,
                "after": after_text,
            }
        )
    return {"student_doc_type": doc_type, "diffs": diffs}
