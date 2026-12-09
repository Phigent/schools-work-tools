from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from ..core.util import normalize_text
from ..core.xlsx import read_xlsx_table, write_xlsx
from .ingest import DIM_ALIASES

DIM_ORDER = ["operation_norm", "task_quality", "safety", "efficiency", "professionalism"]
CN_NAMES = {key: cn for cn, key in DIM_ALIASES.items()}
MAX_SCORE = {"operation_norm": 25, "task_quality": 25, "safety": 15, "efficiency": 15, "professionalism": 20}

DEFAULT_CONFIG: dict[str, Any] = {
    "version": "v1.0",
    "weights": MAX_SCORE.copy(),
    "rounding": "HALF_UP",
    "decimals": 2,
    "pass_line": 60,
    "levels": [
        {"label": "优", "min": 90},
        {"label": "良", "min": 80},
        {"label": "中", "min": 70},
        {"label": "及格", "min": 60},
        {"label": "不及格", "min": 0},
    ],
    "rank_method": "competition",
    "absent_excluded": True,
    "cap_overflow": True,
    "compare_tolerance": 0,
}

BASELINE_HEADERS = ["学号", "姓名", "合计", "排名", "等级", "平均分", "及格率", "口径版本"]


def _dec(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal(0)
    return Decimal(str(value))


def _quant(value: Decimal, decimals: int = 2) -> Decimal:
    quantum = Decimal(1).scaleb(-decimals)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def _fmt(value: Decimal | None) -> str:
    if value is None:
        return ""
    text = format(value.normalize(), "f")
    return text


def normalize_records(grades: list[dict[str, Any]], config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or DEFAULT_CONFIG
    normalized = []
    issues = []
    seen = set()
    for record in grades:
        sid = str(record.get("student_id") or "").strip()
        if not sid:
            issues.append({"student_id": "", "message": "学号缺失", "level": "error"})
            continue
        if sid in seen:
            issues.append({"student_id": sid, "message": "学号重复", "level": "error"})
            continue
        seen.add(sid)
        status = record.get("status", "present")
        dims = {}
        for key in DIM_ORDER:
            value = _dec(record.get("dims", {}).get(key))
            full = Decimal(str(config["weights"][key]))
            if value < 0:
                value = Decimal(0)
                issues.append({"student_id": sid, "message": f"{CN_NAMES[key]}为负数，按0处理", "level": "warning"})
            if value > full:
                if config.get("cap_overflow", True):
                    value = full
                    issues.append({"student_id": sid, "message": f"{CN_NAMES[key]}超满分，置为满分并标记", "level": "warning"})
                else:
                    issues.append({"student_id": sid, "message": f"{CN_NAMES[key]}超满分，保留原值", "level": "warning"})
            dims[key] = value
        total = sum(dims.values(), Decimal(0))
        normalized.append(
            {
                "student_id": sid,
                "name": str(record.get("name") or ""),
                "class_name": str(record.get("class_name") or ""),
                "status": status,
                "dims": dims,
                "normalized_total": total,
                "issues": [i for i in issues if i["student_id"] == sid],
            }
        )
    return {"records": normalized, "issues": issues, "config_version": config["version"]}


def _level(total: Decimal, config: dict[str, Any]) -> str:
    for item in sorted(config["levels"], key=lambda x: _dec(x["min"]), reverse=True):
        if total >= _dec(item["min"]):
            return str(item["label"])
    return str(config["levels"][-1]["label"])


def compute_stats(normalized: list[dict[str, Any]], config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or DEFAULT_CONFIG
    included = [r for r in normalized if r["status"] == "present" or not config.get("absent_excluded", True)]
    absent = [r for r in normalized if r not in included]
    ordered = sorted(included, key=lambda r: (-r["normalized_total"], r["student_id"]))
    ranks: dict[str, int] = {}
    previous_total = None
    previous_rank = 0
    for idx, record in enumerate(ordered, start=1):
        if previous_total is None or record["normalized_total"] != previous_total:
            previous_rank = idx
            previous_total = record["normalized_total"]
        ranks[record["student_id"]] = previous_rank

    pass_line = _dec(config["pass_line"])
    personal = []
    for record in ordered:
        total = record["normalized_total"]
        personal.append(
            {
                "student_id": record["student_id"],
                "name": record["name"],
                "class_name": record.get("class_name", ""),
                "status": record["status"],
                "dims": {k: _fmt(v) for k, v in record["dims"].items()},
                "total": _fmt(total),
                "rank": ranks[record["student_id"]],
                "level": _level(total, config),
                "passed": total >= pass_line,
                "issues": [i["message"] for i in record.get("issues", [])],
            }
        )

    def summarize(items: list[dict[str, Any]], label: str) -> dict[str, Any]:
        count = len(items)
        if count == 0:
            return {"scope": label, "count": 0, "average": "0", "pass_rate": "0", "max": "0", "min": "0"}
        totals = [_dec(item["total"]) for item in items]
        passed = sum(1 for item in items if item["passed"])
        return {
            "scope": label,
            "count": count,
            "average": _fmt(_quant(sum(totals) / Decimal(count), int(config.get("decimals", 2)))),
            "pass_rate": _fmt(_quant(Decimal(passed) / Decimal(count), 4)),
            "max": _fmt(max(totals)),
            "min": _fmt(min(totals)),
        }

    by_class: dict[str, list[dict[str, Any]]] = {}
    for item in personal:
        by_class.setdefault(item.get("class_name") or "未分班", []).append(item)
    class_summary = [summarize(items, name) for name, items in sorted(by_class.items())]
    batch_summary = summarize(personal, "全批次")

    return {
        "config_version": config["version"],
        "personal": personal,
        "class_summary": class_summary,
        "batch_summary": batch_summary,
        "absent": [
            {"student_id": r["student_id"], "name": r["name"], "reason": "缺考或隔离"} for r in absent
        ],
    }


def read_baseline(path: Path) -> dict[str, Any]:
    headers, rows = read_xlsx_table(path)
    records = []
    for row in rows:
        sid = str(row.get("学号") or "").strip()
        if not sid:
            continue
        records.append(
            {
                "student_id": sid,
                "name": str(row.get("姓名") or ""),
                "total": row.get("合计"),
                "rank": row.get("排名"),
                "level": str(row.get("等级") or ""),
                "average": row.get("平均分"),
                "pass_rate": row.get("及格率"),
                "config_version": str(row.get("口径版本") or "").strip(),
            }
        )
    versions = sorted({r["config_version"] for r in records if r["config_version"]})
    return {"headers": headers, "records": records, "versions": versions}


def compare_stats(
    result: dict[str, Any],
    baseline: dict[str, Any] | None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = config or DEFAULT_CONFIG
    diffs: list[dict[str, Any]] = []
    layers: dict[str, Any] = {}

    if not baseline or not baseline.get("records"):
        return {
            "mode": "normal",
            "reproducible": False,
            "layers": {"config": "no_baseline", "format": "no_baseline", "numeric": "no_baseline", "completeness": "no_baseline"},
            "diffs": [{"scope": "baseline", "message": "历史基准缺失，已转普通统计模式"}],
        }

    versions = baseline.get("versions", [])
    config_ok = len(versions) == 1 and versions[0] == config["version"]
    layers["config"] = config_ok
    if not config_ok:
        diffs.append({"scope": "config", "message": f"基准口径版本 {versions or '未知'} 与当前 {config['version']} 不一致"})

    headers = baseline.get("headers", [])
    format_ok = headers[: len(BASELINE_HEADERS)] == BASELINE_HEADERS
    layers["format"] = format_ok
    if not format_ok:
        diffs.append({"scope": "format", "message": f"基准列序应为 {BASELINE_HEADERS}"})

    personal = {r["student_id"]: r for r in result["personal"]}
    baseline_map = {r["student_id"]: r for r in baseline["records"]}
    only_current = sorted(set(personal) - set(baseline_map))
    only_baseline = sorted(set(baseline_map) - set(personal))
    complete_ok = not only_current and not only_baseline
    layers["completeness"] = complete_ok
    if only_current:
        diffs.append({"scope": "completeness", "message": f"当前结果多出学号 {only_current}"})
    if only_baseline:
        diffs.append({"scope": "completeness", "message": f"基准多出学号 {only_baseline}"})

    tolerance = _dec(config.get("compare_tolerance", 0))
    class_lookup = {s["scope"]: s for s in result["class_summary"]}
    numeric_ok = True
    for sid in sorted(set(personal) & set(baseline_map)):
        cur = personal[sid]
        base = baseline_map[sid]
        summary = class_lookup.get(cur.get("class_name") or "未分班", {})
        pairs = [
            ("合计", cur["total"], base["total"]),
            ("排名", str(cur["rank"]), str(base["rank"])),
            ("等级", cur["level"], base["level"]),
            ("平均分", summary.get("average", ""), base["average"]),
            ("及格率", summary.get("pass_rate", ""), base["pass_rate"]),
        ]
        for field, left, right in pairs:
            if field in {"合计", "平均分", "及格率"}:
                try:
                    if abs(_dec(left) - _dec(right)) > tolerance:
                        numeric_ok = False
                        diffs.append({"scope": "numeric", "student_id": sid, "field": field, "current": left, "baseline": right})
                    continue
                except Exception:
                    pass
            if str(left) != str(right):
                numeric_ok = False
                diffs.append({"scope": "numeric", "student_id": sid, "field": field, "current": left, "baseline": right})
    layers["numeric"] = numeric_ok

    return {
        "mode": "reproduction",
        "reproducible": config_ok and format_ok and complete_ok and numeric_ok,
        "layers": layers,
        "diffs": diffs,
    }


def write_stats_xlsx(path: Path, result: dict[str, Any], comparison: dict[str, Any] | None = None) -> Path:
    personal_headers = ["学号", "姓名", "班级", "状态", "合计", "排名", "等级", "及格", "问题标记"]
    personal_rows = [personal_headers]
    for item in result["personal"]:
        personal_rows.append(
            [
                item["student_id"],
                item["name"],
                item.get("class_name", ""),
                item["status"],
                item["total"],
                item["rank"],
                item["level"],
                "是" if item["passed"] else "否",
                "；".join(item.get("issues", [])),
            ]
        )

    summary_rows = [["范围", "人数", "平均分", "及格率", "最高分", "最低分"]]
    for item in result["class_summary"] + [result["batch_summary"]]:
        summary_rows.append(
            [
                item["scope"],
                item["count"],
                item["average"],
                item["pass_rate"],
                item["max"],
                item["min"],
            ]
        )

    absent_rows = [["学号", "姓名", "原因"]]
    for item in result["absent"]:
        absent_rows.append([item["student_id"], item["name"], item["reason"]])

    compare_rows = [["层级", "结果"]]
    if comparison:
        for key, value in comparison.get("layers", {}).items():
            compare_rows.append([key, str(value)])
    diff_rows = [["范围", "学号", "字段", "当前值", "基准值", "说明"]]
    if comparison:
        for diff in comparison.get("diffs", []):
            diff_rows.append(
                [
                    diff.get("scope", ""),
                    diff.get("student_id", ""),
                    diff.get("field", ""),
                    diff.get("current", ""),
                    diff.get("baseline", ""),
                    diff.get("message", ""),
                ]
            )

    return write_xlsx(
        path,
        {
            "个人明细": personal_rows,
            "班级汇总": summary_rows,
            "批次汇总": summary_rows[:2] + summary_rows[-1:],
            "缺考隔离": absent_rows,
            "复现校验": compare_rows,
            "差异清单": diff_rows,
        },
    )
