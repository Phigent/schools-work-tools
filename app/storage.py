from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from .core.errors import ConflictError, NotFoundError
from .core.util import append_jsonl, ensure_dir, new_id, now_iso, read_json, read_jsonl, write_json

ROOT = Path(os.environ.get("BATCH_PLATFORM_HOME", str(Path(__file__).resolve().parent.parent / "storage")))
BATCHES = ROOT / "batches"
LOCK = threading.RLock()

UPLOAD_KINDS = {
    "grades",
    "template_report",
    "template_task",
    "signature",
    "submissions",
    "baseline",
    "config",
}

ALLOWED_TRANSITIONS = {
    "created": {"uploaded"},
    "uploaded": {"parsed", "uploaded"},
    "parsed": {"matched", "configured", "parsed"},
    "matched": {"configured", "matched"},
    "configured": {"processed", "matched"},
    "processed": {"verified", "configured"},
    "verified": {"published", "configured"},
    "published": {"published"},
    "failed": {"uploaded", "parsed"},
}


def init_storage() -> None:
    ensure_dir(ROOT)
    ensure_dir(BATCHES)


class BatchStore:
    def __init__(self, batch_id: str):
        self.batch_id = batch_id
        self.dir = BATCHES / batch_id
        self.meta_path = self.dir / "meta.json"
        self.state_path = self.dir / "state.json"
        self.log_path = self.dir / "logs" / "events.jsonl"
        self.uploads = self.dir / "uploads"
        self.extracted = self.dir / "extracted"
        self.outputs = self.dir / "outputs"
        self.reports = self.dir / "reports"

    @classmethod
    def create(cls, name: str, class_name: str, owner: str, config_version: str) -> "BatchStore":
        init_storage()
        batch_id = new_id("batch")
        store = cls(batch_id)
        for path in (
            store.dir,
            store.uploads,
            store.extracted,
            store.outputs,
            store.reports,
            store.log_path.parent,
        ):
            ensure_dir(path)
        meta = {
            "id": batch_id,
            "name": name,
            "class_name": class_name,
            "owner": owner,
            "config_version": config_version,
            "status": "created",
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        state = {
            "matches": [],
            "comment_overrides": {},
            "verification": [],
            "diffs": [],
            "diff_resolutions": [],
            "stats": {},
            "visual_confirmed": [],
            "publish": {"published": False},
        }
        write_json(store.meta_path, meta)
        write_json(store.state_path, state)
        store.log("system", "batch_created", batch_id, {"owner": owner})
        return store

    @classmethod
    def exists(cls, batch_id: str) -> bool:
        return (BATCHES / batch_id / "meta.json").exists()

    @classmethod
    def list_all(cls) -> list[dict]:
        init_storage()
        out = []
        for meta_path in BATCHES.glob("*/meta.json"):
            try:
                out.append(read_json(meta_path, {}))
            except Exception:
                continue
        return sorted(out, key=lambda m: m.get("created_at", ""), reverse=True)

    @property
    def meta(self) -> dict:
        meta = read_json(self.meta_path)
        if meta is None:
            raise NotFoundError(f"批次不存在: {self.batch_id}")
        return meta

    @property
    def state(self) -> dict:
        state = read_json(self.state_path, {})
        state.setdefault("matches", [])
        state.setdefault("comment_overrides", {})
        state.setdefault("verification", [])
        state.setdefault("diffs", [])
        state.setdefault("diff_resolutions", [])
        state.setdefault("stats", {})
        state.setdefault("visual_confirmed", [])
        state.setdefault("publish", {"published": False})
        return state

    def save_state(self, state: dict) -> None:
        write_json(self.state_path, state)

    def update_meta(self, **fields: Any) -> dict:
        meta = self.meta
        meta.update(fields)
        meta["updated_at"] = now_iso()
        write_json(self.meta_path, meta)
        return meta

    def transition(self, target: str) -> dict:
        with LOCK:
            meta = self.meta
            current = meta.get("status", "created")
            if target == current:
                return meta
            if target not in ALLOWED_TRANSITIONS.get(current, set()):
                raise ConflictError(f"状态不能从 {current} 切换到 {target}")
            return self.update_meta(status=target)

    def log(self, actor: str, action: str, target: str, detail: dict | None = None) -> None:
        append_jsonl(
            self.log_path,
            {
                "at": now_iso(),
                "actor": actor,
                "action": action,
                "target": target,
                "detail": detail or {},
            },
        )

    def events(self) -> list[dict]:
        return read_jsonl(self.log_path)

    def upload_path(self, kind: str, filename: str) -> Path:
        if kind not in UPLOAD_KINDS:
            raise NotFoundError(f"不支持的上传类型: {kind}")
        from .core.util import safe_name

        return self.uploads / f"{kind}__{safe_name(filename)}"

    def uploaded_files(self, kind: str) -> list[Path]:
        prefix = f"{kind}__"
        return sorted(p for p in self.uploads.iterdir() if p.name.startswith(prefix)) if self.uploads.exists() else []
