from __future__ import annotations

import json
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..core.errors import ConflictError, PipelineError, ValidationError
from ..core.util import now_iso, read_json, safe_name, write_json
from ..storage import BatchStore
from .comments import build_comment
from .ingest import classify_file, parse_grades, safe_extract_zip
from .matching import manual_assign, match_files
from .stats import (
    DEFAULT_CONFIG,
    compare_stats,
    compute_stats,
    normalize_records,
    read_baseline,
    write_stats_xlsx,
)
from .templates import validate_template
from .verify import preview_diff, verify_copy
from .writeback import write_report_copy

DEFAULT_OPTIONS: dict[str, Any] = {
    "comment_strategy": "detailed",
    "font_color": "FF0000",
    "signature_width_cm": 4.0,
    "write_signature": True,
}


def _latest(kind_files: list[Path]) -> Path | None:
    return max(kind_files, key=lambda p: p.stat().st_mtime) if kind_files else None


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    return value


def _clear_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _require(store: BatchStore, kind: str, label: str) -> Path:
    path = _latest(store.uploaded_files(kind))
    if not path:
        raise ValidationError(f"缺少{label}", "MISSING_UPLOAD")
    return path


def prepare(store: BatchStore, actor: str) -> dict[str, Any]:
    if store.meta.get("status") == "created":
        store.transition("uploaded")
    grade_path = _require(store, "grades", "成绩表")
    zip_path = _require(store, "submissions", "学生提交压缩包")
    report_template = _require(store, "template_report", "实训报告母版")
    task_template = _require(store, "template_task", "实训工单母版")
    signature = _latest(store.uploaded_files("signature"))

    if zip_path.suffix.lower() != ".zip":
        raise ValidationError("当前版本仅支持 zip 提交包，rar 需先转换", "UNSUPPORTED_ARCHIVE")

    grade_data = parse_grades(grade_path)
    meta = store.meta
    for record in grade_data["records"]:
        record.setdefault("class_name", meta.get("class_name", "未分班"))

    _clear_dir(store.extracted)
    files = safe_extract_zip(zip_path, store.extracted)
    matches = match_files(files, grade_data["records"])

    templates = {
        "report": validate_template(report_template, "report"),
        "worksheet": validate_template(task_template, "worksheet"),
    }
    state = store.state
    state["grades"] = _serialize(grade_data["records"])
    state["grade_issues"] = grade_data["issues"]
    state["matches"] = matches
    state["templates"] = templates
    state["signature"] = str(signature) if signature else ""
    state["options"] = dict(DEFAULT_OPTIONS)
    state["verification"] = []
    state["diffs"] = []
    state["diff_resolutions"] = []
    state["visual_confirmed"] = []
    store.save_state(state)
    store.log(actor, "parse", store.batch_id, {"files": len(files), "grades": len(grade_data["records"])})
    store.transition("parsed")
    return {
        "grades": len(grade_data["records"]),
        "files": len(files),
        "matched": sum(1 for m in matches if m["status"] == "matched"),
        "needs_review": sum(1 for m in matches if m["status"] == "needs_review"),
        "issues": grade_data["issues"],
    }


def matching_manual(
    store: BatchStore, file_id: str, student_id: str, valid_ids: set[str], actor: str
) -> dict[str, Any]:
    state = store.state
    item = manual_assign(state, file_id, student_id, valid_ids)
    store.save_state(state)
    store.log(actor, "manual_match", file_id, {"student_id": student_id})
    return item


def configure(store: BatchStore, options: dict[str, Any], actor: str) -> dict[str, Any]:
    state = store.state
    if not state.get("matches"):
        raise ConflictError("请先完成解析")
    merged = dict(DEFAULT_OPTIONS)
    merged.update({k: v for k, v in options.items() if v is not None})
    version = str(options.get("config_version") or store.meta.get("config_version") or DEFAULT_CONFIG["version"])
    merged["config_version"] = version
    state["options"] = merged
    state["diff_resolutions"] = []
    store.save_state(state)
    store.update_meta(config_version=version)
    store.log(actor, "configure", store.batch_id, {"config_version": version})
    store.transition("configured")
    return merged


def _load_config(store: BatchStore, state: dict[str, Any]) -> dict[str, Any]:
    config_path = _latest(store.uploaded_files("config"))
    config = dict(DEFAULT_CONFIG)
    if config_path:
        try:
            with open(config_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                config.update(loaded)
        except Exception as exc:
            raise ValidationError(f"口径配置解析失败: {exc}", "CONFIG_INVALID")
    config["version"] = str(state["options"].get("config_version") or config["version"])
    return config


def resolve_diff(store: BatchStore, index: int, decision: str, note: str, actor: str) -> dict[str, Any]:
    state = store.state
    diffs = state.get("diffs", [])
    if index < 0 or index >= len(diffs):
        raise ValidationError(f"差异序号不存在: {index}", "DIFF_NOT_FOUND")
    if decision not in {"accept_current", "keep_baseline", "fix_config", "accept", "baseline"}:
        raise ValidationError("不支持的裁决类型", "DECISION_INVALID")
    resolutions = state.setdefault("diff_resolutions", [])
    resolutions[:] = [r for r in resolutions if r.get("index") != index]
    item = {"index": index, "decision": decision, "note": note, "resolved_by": actor, "at": now_iso()}
    resolutions.append(item)
    store.save_state(state)
    store.log(actor, "resolve_diff", store.batch_id, {"index": index, "decision": decision})
    return item


def process(store: BatchStore, actor: str) -> dict[str, Any]:
    state = store.state
    matches = state.get("matches", [])
    pending = [m["filename"] for m in matches if m.get("status") != "matched"]
    if pending:
        raise ConflictError(f"仍有 {len(pending)} 份材料待人工指派", "UNRESOLVED_MATCHES")
    if not state.get("grades"):
        raise ConflictError("请先完成解析")

    options = state.get("options", DEFAULT_OPTIONS)
    config = _load_config(store, state)
    grades = state["grades"]
    normalized = normalize_records(grades, config)["records"]
    grade_map = {r["student_id"]: r for r in grades}
    record_map = {r["student_id"]: r for r in normalized}
    stat_result = compute_stats(normalized, config)

    baseline_path = _latest(store.uploaded_files("baseline"))
    baseline = read_baseline(baseline_path) if baseline_path else None
    comparison = compare_stats(stat_result, baseline, config)

    _clear_dir(store.outputs)
    _clear_dir(store.reports)

    verification = []
    previews = []
    signature_raw = state.get("signature") or ""
    signature_path = Path(signature_raw) if signature_raw else None
    if options.get("write_signature", True):
        if not signature_path or not signature_path.exists():
            raise ConflictError("已开启签名写入，但缺少教师签名图", "SIGNATURE_MISSING")
        if classify_file(signature_path) not in {"other"}:
            pass

    for match in matches:
        sid = match["student_id"]
        doc_type = match["doc_type"]
        grade = grade_map.get(sid, {})
        record = record_map.get(sid)
        if grade.get("status") == "absent" or record is None:
            verification.append(
                {
                    "student_id": sid,
                    "doc_type": doc_type,
                    "passed": False,
                    "status": "isolated",
                    "reasons": ["缺考或隔离，不参与写回"],
                }
            )
            continue
        if match.get("file_kind") != "docx":
            verification.append(
                {
                    "student_id": sid,
                    "doc_type": doc_type,
                    "passed": False,
                    "status": "isolated",
                    "reasons": [f"不支持的文件类型: {match.get('file_kind')}"],
                }
            )
            continue

        comment = str(state.get("comment_overrides", {}).get(sid) or build_comment(record, options.get("comment_strategy", "detailed")))
        expected = dict(record)
        expected["comment"] = comment
        out_dir = store.outputs / safe_name(sid)
        out_path = out_dir / f"{sid}_{safe_name(match.get('name') or grade.get('name', ''))}_{'实训报告' if doc_type == 'report' else '实训工单'}.docx"
        try:
            actions = write_report_copy(
                Path(match["path"]),
                out_path,
                expected,
                comment,
                signature_path,
                options,
                doc_type,
            )
            result = verify_copy(Path(match["path"]), out_path, doc_type, expected, options)
            item = {
                "student_id": sid,
                "doc_type": doc_type,
                "passed": result["passed"],
                "status": "verified" if result["passed"] else "failed",
                "reasons": result["reasons"],
                "checks": result["checks"],
                "actions": actions,
                "output": str(out_path),
            }
            if result["passed"]:
                previews.append({"student_id": sid, "doc_type": doc_type, **preview_diff(Path(match["path"]), out_path, doc_type)})
            else:
                out_path.unlink(missing_ok=True)
        except Exception as exc:
            item = {
                "student_id": sid,
                "doc_type": doc_type,
                "passed": False,
                "status": "failed",
                "reasons": [f"写回异常: {type(exc).__name__}: {exc}"],
                "actions": [],
                "output": "",
            }
        verification.append(item)

    stats_path = store.reports / "成绩统计报表.xlsx"
    write_stats_xlsx(stats_path, stat_result, comparison)
    report = {
        "batch_id": store.batch_id,
        "processed_at": now_iso(),
        "config_version": config["version"],
        "totals": {
            "students": len(grades),
            "submissions": len(matches),
            "verified": sum(1 for v in verification if v["status"] == "verified"),
            "failed": sum(1 for v in verification if v["status"] == "failed"),
            "isolated": sum(1 for v in verification if v["status"] == "isolated"),
        },
        "reproduction": {
            "mode": comparison["mode"],
            "reproducible": comparison["reproducible"],
            "diff_count": len(comparison["diffs"]),
        },
        "verification": verification,
    }
    write_json(store.reports / "批次处理报告.json", report)

    state["stats"] = stat_result
    state["comparison"] = comparison
    state["verification"] = verification
    state["previews"] = previews
    state["diffs"] = comparison["diffs"]
    state["diff_resolutions"] = []
    state["visual_confirmed"] = []
    store.save_state(state)
    store.log(actor, "process", store.batch_id, report["totals"])
    store.transition("processed")
    store.transition("verified")
    return report["totals"]


def visual_confirm(store: BatchStore, student_ids: list[str], actor: str) -> dict[str, Any]:
    state = store.state
    successful = sorted({v["student_id"] for v in state.get("verification", []) if v.get("status") == "verified"})
    unknown = [sid for sid in student_ids if sid not in successful]
    if unknown:
        raise ValidationError(f"学号未通过自动校验或不存在: {unknown}", "VISUAL_TARGET_INVALID")
    confirmed = sorted(set(state.get("visual_confirmed", [])) | set(student_ids))
    state["visual_confirmed"] = confirmed
    store.save_state(state)
    store.log(actor, "visual_confirm", store.batch_id, {"count": len(student_ids)})
    return {"confirmed": confirmed, "required": successful}


def publish(store: BatchStore, actor: str) -> dict[str, Any]:
    state = store.state
    verification = state.get("verification", [])
    failed = [v for v in verification if v.get("status") != "verified"]
    if failed:
        raise ConflictError(f"仍有 {len(failed)} 份材料未通过自动校验", "VERIFICATION_FAILED")
    successful = sorted({v["student_id"] for v in verification})
    confirmed = set(state.get("visual_confirmed", []))
    missing_visual = [sid for sid in successful if sid not in confirmed]
    if missing_visual:
        raise ConflictError(f"仍有 {len(missing_visual)} 名学生未完成视觉抽查确认", "VISUAL_REVIEW_PENDING")
    diffs = state.get("diffs", [])
    resolved = {r["index"] for r in state.get("diff_resolutions", [])}
    unresolved = [i for i in range(len(diffs)) if i not in resolved]
    if unresolved:
        raise ConflictError(f"仍有 {len(unresolved)} 项复现差异未裁决", "DIFF_UNRESOLVED")
    state["publish"] = {"published": True, "by": actor, "at": now_iso()}
    store.save_state(state)
    store.log(actor, "publish", store.batch_id, {})
    store.transition("published")
    return state["publish"]


def build_download_zip(store: BatchStore) -> Path:
    if store.meta.get("status") != "published":
        raise ConflictError("批次尚未定稿发布，不能下载", "NOT_PUBLISHED")
    path = store.reports / f"{store.batch_id}_交付包.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for folder, prefix in ((store.outputs, "批阅文档"), (store.reports, "统计报告")):
            if not folder.exists():
                continue
            for file in folder.rglob("*"):
                if file.is_file() and file.name != path.name:
                    zf.write(file, str(Path(prefix) / file.relative_to(folder)))
        log_path = store.log_path
        if log_path.exists():
            zf.write(log_path, "审计留痕/events.jsonl")
        zf.write(store.meta_path, "批次信息/meta.json")
    return path
