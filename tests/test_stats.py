import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.stats import (  # noqa: E402
    DEFAULT_CONFIG,
    _level,
    _quant,
    compute_stats,
    normalize_records,
)


def make_record(sid, total, status="present", **dims):
    remaining = int(total)
    base = {}
    for key, cap in [("operation_norm", 25), ("task_quality", 25), ("safety", 15), ("efficiency", 15), ("professionalism", 20)]:
        base[key] = min(remaining, cap)
        remaining -= base[key]
    base.update(dims)
    return {
        "student_id": sid,
        "name": sid,
        "class_name": "测试班",
        "status": status,
        "dims": base,
    }


class StatsTests(unittest.TestCase):
    def test_rounding_half_up(self):
        self.assertEqual(_quant(Decimal("59.5"), 0), Decimal(60))
        self.assertEqual(_quant(Decimal("89.5"), 0), Decimal(90))
        self.assertEqual(_quant(Decimal("60.49"), 1), Decimal("60.5"))

    def test_level_boundaries(self):
        self.assertEqual(_level(Decimal("89.5"), DEFAULT_CONFIG), "良")
        self.assertEqual(_level(Decimal("90"), DEFAULT_CONFIG), "优")
        self.assertEqual(_level(Decimal("59.5"), DEFAULT_CONFIG), "不及格")
        self.assertEqual(_level(Decimal("60"), DEFAULT_CONFIG), "及格")

    def test_competition_rank_with_ties(self):
        normalized = normalize_records(
            [make_record("001", 90), make_record("002", 90), make_record("003", 80)],
            DEFAULT_CONFIG,
        )["records"]
        result = compute_stats(normalized, DEFAULT_CONFIG)
        ranks = {r["student_id"]: r["rank"] for r in result["personal"]}
        self.assertEqual(ranks, {"001": 1, "002": 1, "003": 3})

    def test_absent_excluded_from_denominator(self):
        normalized = normalize_records(
            [make_record("001", 90), make_record("002", 60), make_record("003", 0, status="absent")],
            DEFAULT_CONFIG,
        )["records"]
        result = compute_stats(normalized, DEFAULT_CONFIG)
        self.assertEqual(result["batch_summary"]["count"], 2)
        self.assertEqual(result["batch_summary"]["average"], "75")
        self.assertEqual(len(result["absent"]), 1)

    def test_overflow_capped(self):
        normalized = normalize_records([make_record("001", 60, operation_norm=99)], DEFAULT_CONFIG)
        self.assertEqual(normalized["records"][0]["dims"]["operation_norm"], Decimal(25))
        self.assertTrue(any("超满分" in i["message"] for i in normalized["issues"]))


if __name__ == "__main__":
    unittest.main()
