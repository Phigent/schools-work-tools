from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..core.errors import ValidationError
from .ingest import read_docx_text

ID_RE = re.compile(r"(?<!\d)(\d{8,12})(?!\d)")


def _doc_type(filename: str, text: str) -> str:
    name = filename.lower()
    if "工单" in filename or "worksheet" in name or "task" in name:
        return "worksheet"
    if "报告" in filename or "report" in name:
        return "report"
    if "课堂实操评价" in text or "评分标准" in text:
        return "worksheet"
    return "report"


def _candidate_ids(filename: str, text: str) -> tuple[list[str], str]:
    file_ids = ID_RE.findall(filename)
    text_ids = ID_RE.findall(text)
    return file_ids, text_ids


def match_files(files: list[dict[str, Any]], grades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grade_map = {g["student_id"]: g for g in grades}
    results = []
    used: set[tuple[str, str]] = set()
    for idx, file in enumerate(files, start=1):
        path = Path(file["path"])
        text = read_docx_text(path)
        file_ids, text_ids = _candidate_ids(file["original_name"], text)
        grade = None
        confidence = 0.0
        reason = ""
        status = "needs_review"
        source = ""

        if len(file_ids) == 1 and file_ids[0] in grade_map:
            grade = grade_map[file_ids[0]]
            confidence = 0.96
            source = "filename_id"
        elif len(text_ids) == 1 and text_ids[0] in grade_map:
            grade = grade_map[text_ids[0]]
            confidence = 0.86
            source = "document_id"
        else:
            for sid, item in grade_map.items():
                name = str(item.get("name") or "").strip()
                if name and name in file["original_name"]:
                    grade = item
                    confidence = 0.62
                    source = "filename_name"
                    break
                if name and name in text:
                    grade = item
                    confidence = 0.52
                    source = "document_name"
                    break
            if grade is None:
                all_ids = sorted(set(file_ids + text_ids))
                if len(all_ids) == 1 and all_ids[0] not in grade_map:
                    reason = f"学号 {all_ids[0]} 不在成绩表"
                    confidence = 0.35
                elif len(all_ids) > 1:
                    reason = "发现多个候选学号"
                    confidence = 0.25
                else:
                    reason = "未发现可信学号或姓名"

        doc_type = _doc_type(file["original_name"], text)
        sid = grade["student_id"] if grade else ""
        if grade and confidence >= 0.8:
            key = (sid, doc_type)
            if key in used:
                status = "needs_review"
                reason = f"同一学生的{doc_type}文档出现多份"
                sid = ""
                confidence = 0.4
            else:
                used.add(key)
                status = "matched"

        results.append(
            {
                "file_id": f"f{idx:03d}",
                "filename": file["original_name"],
                "stored_name": file["name"],
                "path": file["path"],
                "sha256": file["sha256"],
                "doc_type": doc_type,
                "file_kind": file["kind"],
                "student_id": sid,
                "name": str(grade.get("name") or "") if grade else "",
                "confidence": round(confidence, 2),
                "level": "high" if confidence >= 0.8 else "medium" if confidence >= 0.5 else "low",
                "status": status,
                "source": source,
                "reason": reason,
            }
        )
    return results


def manual_assign(state: dict, file_id: str, student_id: str, valid_ids: set[str]) -> dict:
    if not student_id:
        raise ValidationError("学号不能为空")
    if student_id not in valid_ids:
        raise ValidationError(f"学号 {student_id} 不在成绩表中", "UNKNOWN_STUDENT")
    for match in state["matches"]:
        if match["file_id"] != file_id:
            continue
        if match.get("manual"):
            old_key = (match.get("student_id"), match.get("doc_type"))
        else:
            old_key = None
        for other in state["matches"]:
            if other["file_id"] == file_id:
                continue
            if other.get("student_id") == student_id and other.get("doc_type") == match.get("doc_type"):
                raise ValidationError(
                    f"学号 {student_id} 的{match.get('doc_type')}文档已由 {other['filename']} 占用",
                    "DUPLICATE_ASSIGNMENT",
                )
        match["student_id"] = student_id
        match["confidence"] = 1.0
        match["level"] = "manual"
        match["status"] = "matched"
        match["reason"] = ""
        match["source"] = "manual"
        match["manual"] = True
        _ = old_key
        return match
    raise ValidationError(f"找不到文件记录: {file_id}", "FILE_NOT_FOUND")
