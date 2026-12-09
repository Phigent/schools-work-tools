"""Run a full batch flow without starting the HTTP server."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
WORK = Path(tempfile.mkdtemp(prefix="batch_demo_"))
os.environ["BATCH_PLATFORM_HOME"] = str(WORK)

from app.core.util import read_json  # noqa: E402
from app.services import pipeline  # noqa: E402
from app.storage import BatchStore, init_storage  # noqa: E402

FIXTURES = ROOT / "fixtures"


def main() -> None:
    init_storage()
    store = BatchStore.create("演示批次", "人工智能2401班", "指导教师", "v1.0")
    uploads = {
        "grades": FIXTURES / "成绩表.xlsx",
        "template_report": FIXTURES / "templates" / "实训报告母版.docx",
        "template_task": FIXTURES / "templates" / "实训任务工单母版.docx",
        "signature": FIXTURES / "signature.png",
        "submissions": FIXTURES / "学生提交包.zip",
        "baseline": FIXTURES / "历史基准.xlsx",
    }
    for kind, src in uploads.items():
        shutil.copy2(src, store.upload_path(kind, src.name))

    prepared = pipeline.prepare(store, "指导教师")
    configured = pipeline.configure(store, {"config_version": "v1.0", "comment_strategy": "detailed"}, "指导教师")
    totals = pipeline.process(store, "指导教师")
    report = read_json(store.reports / "批次处理报告.json")
    print("VERIFY_SAMPLE", [(v["student_id"], v["status"], v["reasons"][:2]) for v in report["verification"][:2]])
    print("DIFF_SAMPLE", store.state["diffs"][:3])
    successful = sorted({v["student_id"] for v in store.state["verification"] if v["status"] == "verified"})
    pipeline.visual_confirm(store, successful, "指导教师")
    pipeline.publish(store, "指导教师")
    bundle = pipeline.build_download_zip(store)

    print("PREPARED", prepared)
    print("CONFIG", configured["config_version"], configured["comment_strategy"])
    print("TOTALS", totals)
    print("REPRODUCIBLE", report["reproduction"]["reproducible"], "DIFFS", report["reproduction"]["diff_count"])
    print("BUNDLE", bundle, bundle.stat().st_size, "bytes")
    print("WORKDIR", WORK)
    print("STATUS", store.meta["status"])


if __name__ == "__main__":
    main()
