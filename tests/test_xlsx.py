import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.xlsx import read_xlsx_table, write_xlsx  # noqa: E402


class XlsxTests(unittest.TestCase):
    def test_roundtrip_chinese_headers_and_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.xlsx"
            write_xlsx(
                path,
                {
                    "成绩": [
                        ["学号", "姓名", "合计"],
                        ["2026010101", "张伟", 95],
                        ["2026010102", "李娜", 90.5],
                    ],
                    "汇总": [["范围", "人数"], ["全批次", 2]],
                },
            )
            headers, rows = read_xlsx_table(path, "成绩")
            self.assertEqual(headers, ["学号", "姓名", "合计"])
            self.assertEqual(rows[0]["姓名"], "张伟")
            self.assertEqual(rows[0]["合计"], 95)
            self.assertEqual(rows[1]["合计"], 90.5)

    def test_read_second_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "two.xlsx"
            write_xlsx(path, {"第一页": [["A"], [1]], "第二页": [["B"], [2]]})
            headers, rows = read_xlsx_table(path, "第二页")
            self.assertEqual(headers, ["B"])
            self.assertEqual(rows[0]["B"], 2)


if __name__ == "__main__":
    unittest.main()
