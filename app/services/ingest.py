from __future__ import annotations

import re
import stat
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..core.errors import ValidationError
from ..core.util import ensure_dir, normalize_text, sha256_file, safe_name
from ..core.xlsx import read_xlsx_table

DIM_ALIASES = {
    "操作规范": "operation_norm",
    "任务质量": "task_quality",
    "安全意识": "safety",
    "工作效率": "efficiency",
    "职业素养": "professionalism",
}
ID_HEADERS = {"学号", "studentid", "student_id", "考号"}
NAME_HEADERS = {"姓名", "name", "学生姓名"}
STATUS_HEADERS = {"在场状态", "状态", "status", "出勤"}
TOTAL_HEADERS = {"合计分", "总成绩", "合计", "total"}
MAX_MEMBERS = 200
MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024
MAX_SINGLE_UNCOMPRESSED = 30 * 1024 * 1024
MAX_RATIO = 120


def _lookup(row: dict[str, Any], aliases: set[str]) -> Any:
    for key, value in row.items():
        if normalize_text(key).lower() in {normalize_text(a).lower() for a in aliases}:
            return value
    return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def parse_grades(path: Path) -> dict[str, Any]:
    headers, rows = read_xlsx_table(path)
    records: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    seen: dict[str, int] = {}

    for row_no, row in enumerate(rows, start=2):
        sid = _lookup(row, ID_HEADERS)
        sid = str(sid).strip() if sid is not None else ""
        if not sid or sid.lower() in {"nan", "none"}:
            issues.append({"row": row_no, "level": "error", "message": "学号缺失"})
            continue
        if sid in seen:
            issues.append({"row": row_no, "level": "error", "message": f"学号重复，首次出现在第 {seen[sid]} 行"})
            continue
        seen[sid] = row_no
        name = str(_lookup(row, NAME_HEADERS) or "").strip()
        status_raw = str(_lookup(row, STATUS_HEADERS) or "在场").strip()
        absent = status_raw in {"缺考", "缺席", "absent", "隔离"}
        dims: dict[str, Decimal | None] = {}
        for cn, key in DIM_ALIASES.items():
            value = _decimal(_lookup(row, {cn, key}))
            dims[key] = value
            if value is None and not absent:
                issues.append({"row": row_no, "level": "warning", "message": f"{cn}为空，归一化时按0处理"})
        total = _decimal(_lookup(row, TOTAL_HEADERS))
        records.append(
            {
                "student_id": sid,
                "name": name,
                "status": "absent" if absent else "present",
                "dims": dims,
                "source_total": total,
                "row": row_no,
            }
        )

    errors = [i for i in issues if i["level"] == "error"]
    if errors:
        raise ValidationError(f"成绩表校验失败: {errors[0]['message']}", "GRADE_IMPORT_INVALID")
    if not records:
        raise ValidationError("成绩表没有有效数据行", "GRADE_IMPORT_EMPTY")
    return {"headers": headers, "records": records, "issues": issues}


def _decode_member_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        return name.encode("cp437").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _unsafe_name(name: str) -> bool:
    if not name or "\x00" in name:
        return True
    if name.startswith("/") or name.startswith("\\"):
        return True
    if re.match(r"^[A-Za-z]:", name):
        return True
    if ".." in Path(name.replace("\\", "/")).parts:
        return True
    return False


def safe_extract_zip(path: Path, target: Path) -> list[dict[str, Any]]:
    """Extract a submission archive with traversal, bomb and encryption guards."""
    ensure_dir(target)
    extracted: list[dict[str, Any]] = []
    total = 0
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise ValidationError(f"压缩包成员过多，上限 {MAX_MEMBERS}", "ZIP_TOO_MANY_FILES")
        for info in infos:
            name = _decode_member_name(info)
            if info.flag_bits & 0x1:
                raise ValidationError(f"加密成员不支持: {name}", "ZIP_ENCRYPTED")
            if _unsafe_name(name):
                raise ValidationError(f"检测到不安全路径: {name}", "ZIP_PATH_TRAVERSAL")
            mode = info.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise ValidationError(f"符号链接成员不允许: {name}", "ZIP_SYMLINK")
            if info.file_size > MAX_SINGLE_UNCOMPRESSED:
                raise ValidationError(f"单文件解压后过大: {name}", "ZIP_FILE_TOO_LARGE")
            if info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
                raise ValidationError(f"压缩比异常，疑似压缩炸弹: {name}", "ZIP_RATIO_ABNORMAL")
            total += info.file_size
            if total > MAX_TOTAL_UNCOMPRESSED:
                raise ValidationError("压缩包解压总量超过上限", "ZIP_TOTAL_TOO_LARGE")
            if info.is_dir():
                continue
            clean = safe_name(name, "submission.docx")
            dest = target / clean
            counter = 1
            while dest.exists():
                dest = target / f"{counter}_{clean}"
                counter += 1
            with zf.open(info) as src, open(dest, "wb") as fh:
                fh.write(src.read())
            extracted.append(
                {
                    "original_name": name,
                    "path": str(dest),
                    "name": dest.name,
                    "size": info.file_size,
                    "sha256": sha256_file(dest),
                    "kind": classify_file(dest),
                }
            )
    return extracted


def classify_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            with zipfile.ZipFile(path) as zf:
                if "word/document.xml" in zf.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            return "corrupt"
        return "corrupt"
    if suffix == ".doc":
        return "doc_legacy"
    if suffix == ".pdf":
        return "pdf"
    return "other"


def read_docx_text(path: Path) -> str:
    if classify_file(path) != "docx":
        return ""
    try:
        from docx import Document

        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(parts)
    except Exception:
        return ""
