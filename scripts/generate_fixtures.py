"""Generate demo templates, grade sheets, signature image and submission archive."""
from __future__ import annotations

import struct
import sys
import zipfile
import zlib
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docx import Document  # noqa: E402
from docx.shared import Pt  # noqa: E402

from app.core.xlsx import write_xlsx  # noqa: E402
from app.services.ingest import DIM_ALIASES  # noqa: E731,E402
from app.services.stats import DEFAULT_CONFIG, compute_stats, normalize_records  # noqa: E402

FIXTURES = ROOT / "fixtures"
TEMPLATES = FIXTURES / "templates"
SUBMISSIONS = FIXTURES / "submissions"
DIMS = [("操作规范", 25), ("任务质量", 25), ("安全意识", 15), ("工作效率", 15), ("职业素养", 20)]

STUDENTS = [
    ("2026010101", "张伟", [24, 23, 15, 14, 19], "present"),
    ("2026010102", "李娜", [23, 22, 14, 13, 18], "present"),
    ("2026010103", "王强", [20, 20, 15, 12, 16], "present"),
    ("2026010104", "赵敏", [18, 19, 13, 11, 15], "present"),
    ("2026010105", "陈晨", [15, 16, 12, 10, 12], "present"),
    ("2026010106", "刘洋", [0, 0, 0, 0, 0], "absent"),
]


def _fill_cell(cell, text, bold=False):
    cell.text = str(text)
    for p in cell.paragraphs:
        for run in p.runs:
            run.font.size = Pt(10)
            run.font.bold = bold


def build_report(path: Path, student: dict | None = None):
    doc = Document()
    doc.add_heading("实训报告", 0)
    if student:
        doc.add_paragraph(f"学号：{student['id']}    姓名：{student['name']}")
        doc.add_paragraph(f"学生填写内容：本次实训围绕{student['name']}的操作记录展开，包含操作步骤与问题复盘。")
    table = doc.add_table(rows=10, cols=2)
    table.style = "Table Grid"
    labels = ["课程", "人工智能工程技术", "项目名称", "批量批阅实训", "实训地点", "机房A301", "实训日期", "2026-11-20", "成绩", "________", "学时", "8"]
    for idx, value in enumerate(labels):
        _fill_cell(table.rows[idx // 2].cells[idx % 2], value, bold=(idx % 2 == 0))
    doc.add_heading("七、教师评语", level=2)
    doc.add_paragraph("教师评语：")
    doc.add_paragraph("")
    doc.add_paragraph("指导教师签名：____________    日期：________")
    doc.add_paragraph("学生签名：____________")
    doc.add_paragraph("诚信声明：本人确认本报告内容由本人独立完成。")
    doc.save(str(path))


def build_worksheet(path: Path, student: dict | None = None):
    doc = Document()
    doc.add_heading("实训任务工单", 0)
    if student:
        doc.add_paragraph(f"学号：{student['id']}    姓名：{student['name']}")
        doc.add_paragraph("学生填写内容：已完成环境检查、任务执行与结果复核。")
    doc.add_heading("六、评分标准", level=2)
    standard = doc.add_table(rows=3, cols=2)
    standard.style = "Table Grid"
    _fill_cell(standard.cell(0, 0), "评分步骤")
    _fill_cell(standard.cell(0, 1), "评分标准")
    _fill_cell(standard.cell(1, 0), "过程检查")
    _fill_cell(standard.cell(1, 1), "按操作规范逐项核对")
    _fill_cell(standard.cell(2, 0), "结果复核")
    _fill_cell(standard.cell(2, 1), "按任务质量与职业素养综合判定")
    doc.add_heading("七、5S确认", level=2)
    check = doc.add_table(rows=3, cols=2)
    check.style = "Table Grid"
    _fill_cell(check.cell(0, 0), "检查项目")
    _fill_cell(check.cell(0, 1), "确认状态")
    _fill_cell(check.cell(1, 0), "整理")
    _fill_cell(check.cell(1, 1), "已确认")
    _fill_cell(check.cell(2, 0), "清扫")
    _fill_cell(check.cell(2, 1), "已确认")
    doc.add_heading("九、课堂实操评价", level=2)
    score = doc.add_table(rows=7, cols=3)
    score.style = "Table Grid"
    _fill_cell(score.cell(0, 0), "评价维度")
    _fill_cell(score.cell(0, 1), "满分")
    _fill_cell(score.cell(0, 2), "得分")
    for i, (cn, full) in enumerate([("操作规范", 25), ("任务质量", 25), ("安全意识", 15), ("工作效率", 15), ("职业素养", 20)], start=1):
        _fill_cell(score.cell(i, 0), cn)
        _fill_cell(score.cell(i, 1), str(full))
        _fill_cell(score.cell(i, 2), "")
    _fill_cell(score.cell(6, 0), "合计")
    _fill_cell(score.cell(6, 1), "100")
    _fill_cell(score.cell(6, 2), "")
    doc.add_paragraph("教师综合评语：")
    doc.add_paragraph("")
    doc.add_paragraph("指导教师签名：____________    日期：________")
    doc.add_paragraph("学生签名：____________")
    doc.save(str(path))


def build_signature(path: Path):
    # Minimal red PNG, no external image library required.
    width = height = 160
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            active = abs(x - 80) < 55 and 40 + int(abs(x - 80) * 0.35) < y < 125 - int(abs(x - 80) * 0.25)
            row.extend([210, 35, 35, 255] if active else [255, 255, 255, 0])
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


def student_records():
    return [
        {"id": "2026010101", "name": "张伟", "dims": [24, 23, 15, 14, 19]},
        {"id": "2026010102", "name": "李娜", "dims": [23, 22, 14, 13, 18]},
        {"id": "2026010103", "name": "王强", "dims": [20, 20, 15, 12, 16]},
        {"id": "2026010104", "name": "赵敏", "dims": [18, 19, 13, 11, 15]},
        {"id": "2026010105", "name": "陈晨", "dims": [15, 16, 12, 10, 12]},
        {"id": "2026010106", "name": "刘洋", "dims": [0, 0, 0, 0, 0], "status": "缺考"},
    ]


def generate(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    templates = root / "templates"
    templates.mkdir(exist_ok=True)
    build_report(templates / "实训报告母版.docx")
    build_worksheet(templates / "实训任务工单母版.docx")
    build_signature(root / "signature.png")

    students = student_records()
    grade_rows = [["学号", "姓名", "操作规范", "任务质量", "安全意识", "工作效率", "职业素养", "状态"]]
    for s in students:
        grade_rows.append([s["id"], s["name"], *s["dims"], s.get("status", "在场")])
    from app.core.xlsx import write_xlsx
    write_xlsx(root / "成绩表.xlsx", {"成绩": grade_rows})

    from app.services.stats import compute_stats, normalize_records
    config = DEFAULT_CONFIG
    records = []
    for s in students:
        records.append({
            "student_id": s["id"],
            "name": s["name"],
            "class_name": "人工智能2401班",
            "status": "absent" if s.get("status") == "缺考" else "present",
            "dims": dict(zip(["operation_norm", "task_quality", "safety", "efficiency", "professionalism"], s["dims"])),
        })
    normalized = normalize_records(records, config)["records"]
    result = compute_stats(normalized, config)
    class_avg = result["class_summary"][0]["average"]
    pass_rate = result["class_summary"][0]["pass_rate"]
    by_id = {p["student_id"]: p for p in result["personal"]}
    baseline = [["学号", "姓名", "合计", "排名", "等级", "平均分", "及格率", "口径版本"]]
    for s in students:
        if s.get("status") == "缺考":
            continue
        if s["id"] in by_id:
            p = by_id[s["id"]]
            baseline.append([p["student_id"], p["name"], p["total"], p["rank"], p["level"], class_avg, pass_rate, config["version"]])
        else:
            baseline.append([s["id"], s["name"], 0, "", "缺考", class_avg, pass_rate, config["version"]])
    write_xlsx(root / "历史基准.xlsx", {"基准": baseline})

    import zipfile
    submissions = root / "学生提交包.zip"
    with zipfile.ZipFile(submissions, "w", zipfile.ZIP_DEFLATED) as zf:
        for s in students:
            if s.get("status") == "缺考":
                continue
            report = root / f"_tmp_{s['id']}_report.docx"
            task = root / f"_tmp_{s['id']}_task.docx"
            build_report(report, s)
            build_worksheet(task, s)
            zf.write(report, f"{s['id']}_{s['name']}_实训报告.docx")
            zf.write(task, f"{s['id']}_{s['name']}_实训任务工单.docx")
            report.unlink()
            task.unlink()
    print(f"fixtures generated at {root}")


if __name__ == "__main__":
    import sys
    from pathlib import Path

    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "fixtures"
    generate(root)
