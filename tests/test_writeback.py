import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.util import sha256_file  # noqa: E402
from app.services.verify import verify_copy  # noqa: E402
from app.services.writeback import write_report_copy  # noqa: E402
from scripts.generate_fixtures import build_report, build_worksheet  # noqa: E402

STUDENT = {"id": "2026010101", "name": "张伟"}
RECORD = {
    "student_id": "2026010101",
    "name": "张伟",
    "dims": {
        "operation_norm": 24,
        "task_quality": 23,
        "safety": 15,
        "efficiency": 14,
        "professionalism": 19,
    },
    "normalized_total": 95,
}
COMMENT = "操作规范得分 24/25，表现稳定。综合成绩 95 分，最终以教师终审为准。"
OPTIONS = {"font_color": "FF0000", "signature_width_cm": 4.0, "write_signature": True}


class WritebackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.signature = ROOT / "fixtures" / "signature.png"
        if not self.signature.exists():
            from scripts.generate_fixtures import generate
            generate(ROOT / "fixtures")

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_writeback_preserves_source_and_passes_verify(self):
        src = self.dir / "报告.docx"
        out = self.dir / "out" / "报告_批阅.docx"
        build_report(src, STUDENT)
        before = sha256_file(src)
        actions = write_report_copy(src, out, RECORD, COMMENT, self.signature, OPTIONS, "report")
        result = verify_copy(src, out, "report", {**RECORD, "comment": COMMENT}, OPTIONS)
        self.assertTrue(result["passed"], result["reasons"])
        self.assertEqual(sha256_file(src), before)
        self.assertTrue(any(a["anchor"] == "总成绩" for a in actions))
        self.assertTrue(result["checks"]["protected"])

    def test_worksheet_writeback_preserves_source_and_passes_verify(self):
        src = self.dir / "工单.docx"
        out = self.dir / "out" / "工单_批阅.docx"
        build_worksheet(src, STUDENT)
        before = sha256_file(src)
        write_report_copy(src, out, RECORD, COMMENT, self.signature, OPTIONS, "worksheet")
        result = verify_copy(src, out, "worksheet", {**RECORD, "comment": COMMENT}, OPTIONS)
        self.assertTrue(result["passed"], result["reasons"])
        self.assertEqual(sha256_file(src), before)
        self.assertTrue(result["checks"]["scores"])
        self.assertTrue(result["checks"]["signature"])


if __name__ == "__main__":
    unittest.main()
