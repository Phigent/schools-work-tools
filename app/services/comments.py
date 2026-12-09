from __future__ import annotations

from decimal import Decimal
from typing import Any

from .ingest import DIM_ALIASES

CN_NAMES = {key: cn for cn, key in DIM_ALIASES.items()}
MAX_SCORE = {"operation_norm": 25, "task_quality": 25, "safety": 15, "efficiency": 15, "professionalism": 20}

LEVEL_TEMPLATES = {
    "high": "{name}得分 {score}/{full}，表现稳定。",
    "good": "{name}得分 {score}/{full}，达到良好区间。",
    "pass": "{name}得分 {score}/{full}，仍有提升空间。",
    "low": "{name}得分 {score}/{full}，建议针对性补练。",
}


def _fmt(value: Decimal | int | float | None) -> str:
    if value is None:
        return "0"
    dec = Decimal(str(value))
    if dec == dec.to_integral_value():
        return str(int(dec))
    return format(dec.normalize(), "f")


def _level(score: Decimal | None, full: int) -> str:
    value = Decimal(score or 0)
    ratio = value / Decimal(full)
    if ratio >= Decimal("0.9"):
        return "high"
    if ratio >= Decimal("0.75"):
        return "good"
    if ratio >= Decimal("0.6"):
        return "pass"
    return "low"


def build_comment(record: dict[str, Any], strategy: str = "detailed") -> str:
    """Generate a fact-bound comment from fixed templates. No free generation."""
    dims = record.get("dims", {})
    total = record.get("normalized_total")
    if total is None:
        total = record.get("source_total") or sum(Decimal(str(dims.get(k) or 0)) for k in MAX_SCORE)

    sentences = []
    if strategy == "concise":
        weakest = min(MAX_SCORE, key=lambda k: _level(dims.get(k), MAX_SCORE[k]) == "low")
        sentences.append(f"综合成绩 {_fmt(total)} 分。")
        sentences.append(LEVEL_TEMPLATES[_level(dims.get(weakest), MAX_SCORE[weakest])].format(
            name=CN_NAMES[weakest], score=_fmt(dims.get(weakest)), full=MAX_SCORE[weakest]
        ))
        return "".join(sentences)

    for key, full in MAX_SCORE.items():
        level = _level(dims.get(key), full)
        if level in {"high", "low"} or strategy == "full":
            sentences.append(
                LEVEL_TEMPLATES[level].format(
                    name=CN_NAMES[key], score=_fmt(dims.get(key)), full=full
                )
            )
    sentences.append(f"综合成绩 {_fmt(total)} 分，评语依据评分维度自动归集，最终以教师终审为准。")
    return "".join(sentences)
