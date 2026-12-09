"""Minimal XLSX reader/writer built on the standard library.

Scope: first-sheet table import and multi-sheet table export with inline
strings. It intentionally avoids third-party dependencies so the workbench
runs in a locked-down teaching environment.
"""

from __future__ import annotations

import html
import re
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

Q = lambda tag: f"{{{MAIN_NS}}}{tag}"  # noqa: E731


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Za-z]+", ref or "")
    if not letters:
        return 0
    idx = 0
    for ch in letters.group(0).upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _col_letter(idx: int) -> str:
    idx += 1
    out = ""
    while idx:
        idx, rem = divmod(idx - 1, 26)
        out = chr(65 + rem) + out
    return out


def _escape(text: str) -> str:
    return html.escape(str(text), quote=True)


def _shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    values = []
    for si in root.findall(Q("si")):
        values.append("".join(t.text or "" for t in si.iter(Q("t"))))
    return values


def _sheet_paths(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rels = {r.attrib["Id"]: r.attrib["Target"] for r in rel_root}
    out = []
    for sheet in workbook.find(Q("sheets")) or []:
        rid = sheet.attrib.get(f"{{{REL_NS}}}id")
        target = rels.get(rid, "")
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = "xl/" + target.lstrip("./")
        if path not in zf.namelist():
            alt = "xl/worksheets/" + target.split("/")[-1]
            path = alt if alt in zf.namelist() else path
        out.append((sheet.attrib.get("name", f"Sheet{len(out)+1}"), path))
    return out


def _cell_value(cell: ET.Element, shared: list[str]) -> Any:
    ctype = cell.attrib.get("t")
    if ctype == "inlineStr":
        node = cell.find(Q("is"))
        if node is None:
            return ""
        return "".join(t.text or "" for t in node.iter(Q("t")))
    v = cell.find(Q("v"))
    raw = v.text if v is not None else None
    if raw is None:
        return None
    if ctype == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return raw
    if ctype in {"str", "e"}:
        return raw
    if ctype == "b":
        return raw == "1"
    try:
        number = Decimal(raw)
        return int(number) if number == number.to_integral_value() else float(number)
    except Exception:
        return raw


def read_xlsx_rows(path: Path | str, sheet: str | None = None) -> list[list[Any]]:
    """Read one sheet as a rectangular list of rows."""
    path = Path(path)
    with zipfile.ZipFile(path) as zf:
        shared = _shared_strings(zf)
        sheets = _sheet_paths(zf)
        if not sheets:
            return []
        name, sheet_path = sheets[0]
        if sheet:
            for candidate in sheets:
                if candidate[0] == sheet:
                    name, sheet_path = candidate
                    break
        root = ET.fromstring(zf.read(sheet_path))
        rows: list[list[Any]] = []
        for row in root.iter(Q("row")):
            cells: dict[int, Any] = {}
            for cell in row.findall(Q("c")):
                idx = _col_index(cell.attrib.get("r", ""))
                cells[idx] = _cell_value(cell, shared)
            if not cells:
                rows.append([])
                continue
            width = max(cells) + 1
            rows.append([cells.get(i) for i in range(width)])
        while rows and not any(v not in (None, "") for v in rows[-1]):
            rows.pop()
        return rows


def read_xlsx_table(path: Path | str, sheet: str | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    rows = read_xlsx_rows(path, sheet)
    if not rows:
        return [], []
    header_idx = 0
    for i, row in enumerate(rows):
        if any(str(v).strip() for v in row if v is not None):
            header_idx = i
            break
    headers = [str(v).strip() if v is not None else "" for v in rows[header_idx]]
    records = []
    for row in rows[header_idx + 1 :]:
        if not any(v not in (None, "") for v in row):
            continue
        record = {}
        for i, key in enumerate(headers):
            if key:
                record[key] = row[i] if i < len(row) else None
        records.append(record)
    return headers, records


def _sanitize_sheet_name(name: str) -> str:
    cleaned = re.sub(r"[\\/*?:\[\]]", "_", str(name))[:31]
    return cleaned or "Sheet"


def _cell_xml(ref: str, value: Any) -> str:
    if value is None or value == "":
        return f'<c r="{ref}"/>'
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float, Decimal)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    text = _escape(value)
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet_xml(rows: Iterable[Iterable[Any]]) -> bytes:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<worksheet xmlns="{MAIN_NS}"><sheetData>',
    ]
    for r_idx, row in enumerate(rows, start=1):
        parts.append(f'<row r="{r_idx}">')
        for c_idx, value in enumerate(row):
            parts.append(_cell_xml(f"{_col_letter(c_idx)}{r_idx}", value))
        parts.append("</row>")
    parts.append("</sheetData></worksheet>")
    return "".join(parts).encode("utf-8")


def write_xlsx(path: Path | str, sheets: dict[str, list[list[Any]]]) -> Path:
    """Write a simple multi-sheet workbook. Values are inline strings or numbers."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [(name, _sanitize_sheet_name(name)) for name in sheets]
    seen = {}
    unique = []
    for original, clean in names:
        if clean in seen:
            seen[clean] += 1
            final = f"{clean[:27]}_{seen[clean]}"
        else:
            seen[clean] = 0
            final = clean
        unique.append((original, final))

    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<Types xmlns="{CONTENT_NS}">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
    ]
    for _, final in unique:
        content_types.append(
            f'<Override PartName="/xl/worksheets/{final}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    workbook = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}"><sheets>',
    ]
    rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<Relationships xmlns="{PKG_REL_NS}">',
    ]
    for idx, (original, final) in enumerate(unique, start=1):
        workbook.append(f'<sheet name="{_escape(final)}" sheetId="{idx}" r:id="rId{idx}"/>')
        rels.append(
            f'<Relationship Id="rId{idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/{final}.xml"/>'
        )
    workbook.append("</sheets></workbook>")
    rels.append("</Relationships>")

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "".join(content_types))
        zf.writestr("_rels/.rels", f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG_REL_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        zf.writestr("xl/workbook.xml", "".join(workbook))
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        for (original, final) in unique:
            zf.writestr(f"xl/worksheets/{final}.xml", _sheet_xml(sheets[original]))
    return path
