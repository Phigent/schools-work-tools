import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.storage as storage_module  # noqa: E402
from app.core.util import read_json  # noqa: E402
from app.services import pipeline  # noqa: E402
from app.storage import BatchStore  # noqa: E402


class PipelineTests(unittest.TestCase):
    def test_full_flow_with_fixtures(self):
        fixtures = ROOT / "fixtures"
        if not (fixtures / "成绩表.xlsx").exists():
            from scripts.generate_fixtures import generate
            generate(fixtures)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(storage_module, "ROOT", root), patch.object(storage_module, "BATCHES", root / "batches"):
                store = BatchStore.create("测试批次", "人工智能2401班", "指导教师", "v1.0")
                uploads = {
                    "grades": fixtures / "成绩表.xlsx",
                    "template_report": fixtures / "templates" / "实训报告母版.docx",
                    "template_task": fixtures / "templates" / "实训任务工单母版.docx",
                    "signature": fixtures / "signature.png",
                    "submissions": fixtures / "学生提交包.zip",
                    "baseline": fixtures / "历史基准.xlsx",
                }
                for kind, src in uploads.items():
                    shutil.copy2(src, store.upload_path(kind, src.name))

                prepared = pipeline.prepare(store, "指导教师")
                self.assertEqual(prepared["grades"], 6)
                self.assertEqual(prepared["files"], 10)
                self.assertEqual(prepared["needs_review"], 0)

                pipeline.configure(store, {"config_version": "v1.0", "comment_strategy": "detailed"}, "指导教师")
                totals = pipeline.process(store, "指导教师")
                self.assertEqual(totals["verified"], 10)
                self.assertEqual(totals["failed"], 0)

                report = read_json(store.reports / "批次处理报告.json")
                self.assertTrue(report["reproduction"]["reproducible"])

                successful = sorted({v["student_id"] for v in store.state["verification"] if v["passed"]})
                pipeline.visual_confirm(store, successful, "指导教师")
                pipeline.publish(store, "指导教师")
                bundle = pipeline.build_download_zip(store)
                self.assertTrue(bundle.exists())
                self.assertGreater(bundle.stat().st_size, 10000)


if __name__ == "__main__":
    unittest.main()
