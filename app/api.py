from __future__ import annotations

import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .core.errors import AppError, NotFoundError, ValidationError
from .core.util import sha256_bytes
from .security import assert_access, get_user, public_users, require_role, require_write
from .services import pipeline
from .storage import BatchStore, UPLOAD_KINDS, init_storage

MAX_BODY = 120 * 1024 * 1024
STATIC_DIR = Path(__file__).resolve().parent / "static"

BATCH_RE = re.compile(r"^/api/batches/([^/]+)(?:/(.+))?$")


class APIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BatchWorkbench/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[http] {self.address_string()} - {fmt % args}")

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValidationError("Content-Length 无效")
        if length > MAX_BODY:
            raise ValidationError("请求体超过 120MB 上限", "BODY_TOO_LARGE")
        return self.rfile.read(length) if length else b""

    def _json_body(self) -> dict[str, Any]:
        raw = self._body()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValidationError("请求体无法解析为合法 JSON")
        if not isinstance(data, dict):
            raise ValidationError("请求体必须是 JSON 对象")
        return data

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.wfile.flush()

    def send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def send_bytes(self, body: bytes, content_type: str, filename: str | None = None) -> None:
        extra = {}
        if filename:
            ascii_name = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in Path(filename).name)
            extra["Content-Disposition"] = f'attachment; filename="{ascii_name}"'
        self._send(200, body, content_type, extra)

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        try:
            if path == "/api/health":
                self.send_json({"ok": True, "service": "batch-grading-workbench", "version": __version__})
                return
            if not path.startswith("/api/"):
                self._serve_static(path)
                return
            self._route_api(method, path, query)
        except AppError as exc:
            self.send_json(exc.as_dict(), exc.status)
        except Exception as exc:
            self.send_json(
                {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}"}},
                500,
            )

    def _serve_static(self, path: str) -> None:
        if path == "/":
            path = "/index.html"
        relative = path.lstrip("/")
        candidate = (STATIC_DIR / relative).resolve()
        if STATIC_DIR.resolve() not in candidate.parents and candidate != STATIC_DIR.resolve():
            raise NotFoundError("资源不存在")
        if not candidate.is_file():
            raise NotFoundError("资源不存在")
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {"application/javascript"}:
            content_type += "; charset=utf-8"
        self.send_bytes(candidate.read_bytes(), content_type)

    def _store(self, batch_id: str) -> BatchStore:
        if not BatchStore.exists(batch_id):
            raise NotFoundError(f"批次不存在: {batch_id}")
        return BatchStore(batch_id)

    def _route_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        user = get_user(self.headers)
        if path == "/api/users" and method == "GET":
            require_role(user, "admin")
            self.send_json({"ok": True, "data": public_users()})
            return

        if path == "/api/batches" and method == "GET":
            batches = BatchStore.list_all()
            data = [b for b in batches if user.role == "admin" or b.get("owner") == user.name]
            self.send_json({"ok": True, "data": data})
            return

        if path == "/api/batches" and method == "POST":
            require_write(user)
            payload = self._json_body()
            name = str(payload.get("name") or "").strip()
            class_name = str(payload.get("class_name") or "").strip()
            config_version = str(payload.get("config_version") or "v1.0").strip()
            if not name:
                raise ValidationError("批次名称不能为空")
            store = BatchStore.create(name, class_name, user.name, config_version)
            self.send_json({"ok": True, "data": store.meta}, 201)
            return

        match = BATCH_RE.match(path)
        if not match:
            raise NotFoundError("接口不存在")
        batch_id, sub = match.groups()
        store = self._store(batch_id)
        assert_access(user, store.meta)
        sub = sub or ""

        if method == "PUT" and sub.startswith("uploads/"):
            require_write(user)
            kind = sub.split("/", 1)[1]
            if kind not in UPLOAD_KINDS:
                raise ValidationError(f"不支持的上传类型: {kind}")
            filename = query.get("filename", ["upload.bin"])[0]
            data = self._body()
            if not data:
                raise ValidationError("上传内容为空")
            target = store.upload_path(kind, filename)
            target.write_bytes(data)
            if store.meta.get("status") == "created":
                store.transition("uploaded")
            store.log(user.name, "upload", kind, {"filename": filename, "size": len(data), "sha256": sha256_bytes(data)})
            self.send_json({"ok": True, "data": {"kind": kind, "filename": target.name, "size": len(data)}})
            return

        if method == "POST" and sub == "parse":
            require_write(user)
            self.send_json({"ok": True, "data": pipeline.prepare(store, user.name)})
            return

        if method == "GET" and sub == "matches":
            state = store.state
            self.send_json(
                {
                    "ok": True,
                    "data": {
                        "matches": state["matches"],
                        "grades": state.get("grades", []),
                        "issues": state.get("grade_issues", []),
                    },
                }
            )
            return

        if method == "POST" and sub == "matches/manual":
            require_write(user)
            payload = self._json_body()
            valid_ids = {str(g["student_id"]) for g in store.state.get("grades", [])}
            item = pipeline.matching_manual(store, str(payload.get("file_id") or ""), str(payload.get("student_id") or ""), valid_ids, user.name)
            self.send_json({"ok": True, "data": item})
            return

        if method == "POST" and sub == "configure":
            require_write(user)
            self.send_json({"ok": True, "data": pipeline.configure(store, self._json_body(), user.name)})
            return

        if method == "POST" and sub == "comments":
            require_write(user)
            payload = self._json_body()
            state = store.state
            overrides = dict(state.get("comment_overrides", {}))
            for sid, comment in payload.items():
                if not str(comment).strip():
                    overrides.pop(sid, None)
                else:
                    overrides[sid] = str(comment)
            state["comment_overrides"] = overrides
            store.save_state(state)
            store.log(user.name, "edit_comments", store.batch_id, {"count": len(overrides)})
            self.send_json({"ok": True, "data": {"count": len(overrides)}})
            return

        if method == "POST" and sub == "process":
            require_write(user)
            self.send_json({"ok": True, "data": pipeline.process(store, user.name)})
            return

        if method == "GET" and sub == "report":
            report_path = store.reports / "批次处理报告.json"
            if not report_path.exists():
                raise NotFoundError("批次尚未处理")
            self.send_json({"ok": True, "data": json.loads(report_path.read_text(encoding="utf-8"))})
            return

        if method == "GET" and sub == "stats":
            state = store.state
            self.send_json(
                {
                    "ok": True,
                    "data": {
                        "stats": state.get("stats", {}),
                        "comparison": state.get("comparison", {}),
                        "diffs": state.get("diffs", []),
                        "resolutions": state.get("diff_resolutions", []),
                    },
                }
            )
            return

        if method == "GET" and sub == "preview":
            sid = query.get("student_id", [""])[0]
            doc_type = query.get("doc_type", [""])[0]
            previews = store.state.get("previews", [])
            data = [p for p in previews if (not sid or p.get("student_id") == sid) and (not doc_type or p.get("doc_type") == doc_type)]
            self.send_json({"ok": True, "data": data})
            return

        if method == "POST" and sub == "diffs/resolve":
            require_write(user)
            payload = self._json_body()
            item = pipeline.resolve_diff(
                store,
                int(payload.get("index", -1)),
                str(payload.get("decision") or ""),
                str(payload.get("note") or ""),
                user.name,
            )
            self.send_json({"ok": True, "data": item})
            return

        if method == "POST" and sub == "visual-confirm":
            require_write(user)
            payload = self._json_body()
            ids = [str(x) for x in payload.get("student_ids", [])]
            self.send_json({"ok": True, "data": pipeline.visual_confirm(store, ids, user.name)})
            return

        if method == "POST" and sub == "publish":
            require_write(user)
            self.send_json({"ok": True, "data": pipeline.publish(store, user.name)})
            return

        if method == "GET" and sub == "download":
            require_write(user)
            path = pipeline.build_download_zip(store)
            self.send_bytes(path.read_bytes(), "application/zip", path.name)
            return

        if method == "GET" and sub == "logs":
            self.send_json({"ok": True, "data": store.events()})
            return

        if method == "GET" and sub == "meta":
            self.send_json({"ok": True, "data": store.meta})
            return

        raise NotFoundError("接口不存在")
