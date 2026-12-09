from __future__ import annotations

import re
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Cm, RGBColor
from docx.table import Table

from ..core.errors import PipelineError, ValidationError
from ..core.util import normalize_text
from .ingest import DIM_ALIASES
from .templates import AnchorMatch, UNDERSCORE_RE, find_anchor

CN_TO_KEY = {cn: key for cn, key in DIM_ALIASES.items()}
MAX_SCORE = {"operation_norm": 25, "task_quality": 25, "safety": 15, "efficiency": 15, "professionalism": 20}


def _fmt(value: Any) -> str:
    if value is None:
        return "0"
    dec = Decimal(str(value))
    return str(int(dec)) if dec == dec.to_integral_value() else format(dec.normalize(), "f")


def _red(hex_color: str) -> RGBColor:
    try:
        return RGBColor.from_string(hex_color.replace("#", "").upper())
    except Exception:
        return RGBColor(255, 0, 0)


def _set_cell(cell: Any, value: str, color: RGBColor) -> str:
    before = cell.text or ""
    paragraph = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
    if paragraph.runs:
        paragraph.runs[0].text = value
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(value)
    for run in paragraph.runs:
        run.font.color.rgb = color
    for extra in cell.paragraphs[1:]:
        for run in extra.runs:
            run.text = ""
    return before


def _set_paragraph(paragraph: Any, value: str, color: RGBColor) -> str:
    before = paragraph.text or ""
    if paragraph.runs:
        paragraph.runs[0].text = value
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(value)
    for run in paragraph.runs:
        run.font.color.rgb = color
    return before


def _validate_signature(path: Path) -> None:
    if not path.exists():
        raise ValidationError("教师签名图不存在", "SIGNATURE_MISSING")
    if path.stat().st_size > 5 * 1024 * 1024:
        raise ValidationError("教师签名图超过 5MB", "SIGNATURE_TOO_LARGE")
    head = path.read_bytes()[:12]
    if not head.startswith(b"\x89PNG\r\n\x1a\n") and not head.startswith(b"\xff\xd8\xff"):
        raise ValidationError("签名图仅支持 PNG 或 JPG", "SIGNATURE_FORMAT")


def _insert_signature(paragraph: Any, image_path: Path, width_cm: float) -> str:
    _validate_signature(image_path)
    before = paragraph.text or ""
    target = None
    for run in paragraph.runs:
        if UNDERSCORE_RE.search(run.text or ""):
            target = run
            break
    if target is None:
        run = paragraph.add_run()
        run.add_picture(str(image_path), width=Cm(width_cm))
        return before
    text = target.text or ""
    match = UNDERSCORE_RE.search(text)
    prefix = text[: match.start()]
    suffix = text[match.end() :]
    target.text = prefix
    target.add_picture(str(image_path), width=Cm(width_cm))
    if suffix:
        suffix_run = paragraph.add_run(suffix)
        target._r.addnext(suffix_run._r)
    return before


def _score_column(table: Table) -> int:
    header = table.rows[0].cells
    for i, cell in enumerate(header):
        if "得分" in normalize_text(cell.text or ""):
            return i
    raise PipelineError("评分表缺少得分列", "SCORE_COLUMN_MISSING")


def _write_scores(doc: Document, record: dict[str, Any], color: RGBColor) -> list[dict[str, Any]]:
    anchor: AnchorMatch = find_anchor(doc, "worksheet_scores")
    table: Table = anchor.target
    col = _score_column(table)
    actions = []
    for row in table.rows[1:]:
        cells = row.cells
        if len(cells) <= col:
            continue
        label = normalize_text(cells[0].text or "")
        key = CN_TO_KEY.get(label)
        if key:
            value = _fmt(record["dims"].get(key))
            before = _set_cell(cells[col], value, color)
            actions.append({"anchor": label, "level": anchor.level, "before": before, "after": value})
        elif "合计" in label:
            value = _fmt(record.get("normalized_total"))
            before = _set_cell(cells[col], value, color)
            actions.append({"anchor": "合计", "level": anchor.level, "before": before, "after": value})
    return actions


def write_report_copy(
    src: Path,
    dst: Path,
    record: dict[str, Any],
    comment: str,
    signature: Path | None,
    options: dict[str, Any],
    doc_type: str,
) -> list[dict[str, Any]]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    doc = Document(str(dst))
    color = _red(str(options.get("font_color", "FF0000")))
    actions: list[dict[str, Any]] = []

    if doc_type == "report":
        anchor = find_anchor(doc, "report_grade")
        value = _fmt(record.get("normalized_total"))
        before = _set_cell(anchor.target, value, color)
        actions.append({"anchor": "总成绩", "level": anchor.level, "before": before, "after": value})
        anchor = find_anchor(doc, "report_comment")
        before = _set_paragraph(anchor.target, comment, color)
        actions.append({"anchor": "教师评语", "level": anchor.level, "before": before, "after": comment[:80]})
        if signature and options.get("write_signature", True):
            anchor = find_anchor(doc, "report_signature")
            before = _insert_signature(anchor.target, signature, float(options.get("signature_width_cm", 4.0)))
            actions.append({"anchor": "签名图", "level": anchor.level, "before": before, "after": "[image]"})
    elif doc_type == "worksheet":
        actions.extend(_write_scores(doc, record, color))
        anchor = find_anchor(doc, "worksheet_comment")
        before = _set_paragraph(anchor.target, comment, color)
        actions.append({"anchor": "综合评语", "level": anchor.level, "before": before, "after": comment[:80]})
        if signature and options.get("write_signature", True):
            anchor = find_anchor(doc, "worksheet_signature")
            before = _insert_signature(anchor.target, signature, float(options.get("signature_width_cm", 4.0)))
            actions.append({"anchor": "签名图", "level": anchor.level, "before": before, "after": "[image]"})
    else:
        raise PipelineError(f"不支持的文档类型: {doc_type}")

    doc.save(str(dst))
    return actions
