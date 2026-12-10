"""KTV Agent COMBINED server — single port, static frontend + AI chat API.

Merges serve_web.py (static files with cache-busting + Range support)
and agent_chat_api.py (/health, /chat) into ONE ThreadingHTTPServer.

Why single port?
  - Only ONE tunnel (localtunnel/serveo) needed — simpler, more reliable.
  - Same-origin AI calls: frontend does fetch('/chat') — no CORS, no AI_PUBLIC URL hacking.
  - Perfect for demos: classmate opens ONE URL → everything works.

Usage:
    python serve_combined.py           # 0.0.0.0:8510
    PORT=9000 python serve_combined.py # custom port
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import pathlib
import re
import sys
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = pathlib.Path(__file__).parent / "web"
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8510"))

# --- Lazy Agent service ---
_service = None
_service_key = None
DEFAULT_ROOM = ""
DEFAULT_USER = "声场用户"


def get_service(room: str, user: str, use_sub_agents: bool = True):
    global _service, _service_key
    key = (room, user)
    if _service is None or _service_key != key:
        from agent.ktv_agent import KTVAgentService
        _service = KTVAgentService(
            room_id=room,
            current_user=user,
            prefer_llm=True,
            max_steps=10,
            use_sub_agents=use_sub_agents,
            cloud_mode=True,
        )
        _service_key = key
    return _service


# --- Range file helper (copied from serve_web.py) ---
class _RangeFile:
    def __init__(self, handle, remaining):
        self._handle = handle
        self._remaining = remaining

    def read(self, size=-1):
        if self._remaining <= 0:
            return b""
        if size is None or size < 0 or size > self._remaining:
            size = self._remaining
        data = self._handle.read(size)
        self._remaining -= len(data)
        return data

    def close(self):
        self._handle.close()


# --- Combined handler ---
class CombinedHandler(http.server.SimpleHTTPRequestHandler):
    server_version = "KTVAgent/3.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    # === Shared headers ===
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    # === Override Range support (serve_web.py logic) ===
    def _range_bounds(self, header, size):
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
        if not match:
            return None
        start_text, end_text = match.groups()
        if not start_text and not end_text:
            return None
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                return None
            return max(0, size - suffix), size - 1
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
        if start >= size or end < start:
            return None
        return start, min(end, size - 1)

    def send_head(self):
        # API routes bypass static serving entirely
        u = urlparse(self.path)
        if u.path.startswith("/chat") or u.path.startswith("/health") or u.path.startswith("/queue"):
            return super().send_head()  # will 404, API handled in do_GET/do_POST

        range_header = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not range_header or os.path.isdir(path):
            return super().send_head()

        bounds = self._range_bounds(range_header, os.path.getsize(path) if os.path.isfile(path) else 0)
        if bounds is None:
            return super().send_head()

        start, end = bounds
        try:
            handle = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None

        stat = os.fstat(handle.fileno())
        handle.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{stat.st_size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Last-Modified", self.date_time_string(stat.st_mtime))
        self.end_headers()
        return _RangeFile(handle, end - start + 1)

    # === API handlers ===
    @staticmethod
    def _redact(val: str) -> str:
        if not val:
            return val
        if val.startswith("sk-") and len(val) >= 10:
            return val[:6] + "****" + val[-4:]
        return val

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)

        # --- API routes (same-origin, no tunnel needed) ---
        if u.path == "/health":
            try:
                from agent.api_config import load_from_env
                cfg = load_from_env()
                has_key = bool(cfg.api_key)
                base = self._redact(cfg.api_base)
            except Exception:
                has_key, base = False, ""
            self._json({
                "ok": True, "service": "ktv-chat-api",
                "version": "3.0-combined",
                "llm_configured": has_key, "api_base": base,
                "data_source": "cloud", "queue_authority": "web/index.html -> ktv_room_queue",
                "server_mode": "single_port_combined",
            })
            return
        if u.path == "/queue":
            self._json({"ok": False, "error": "queue lives in cloud ktv_room_queue"}, 410)
            return

        # --- Everything else = static file ---
        super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/chat":
            self._json({"ok": False, "error": "not found"}, 404)
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception as exc:
            self._json({"ok": False, "error": f"bad json: {exc}"}, 400)
            return

        text = (data.get("text") or "").strip()
        if not text:
            self._json({"ok": False, "error": "text 不能为空"}, 400)
            return

        room = str(data.get("room") or DEFAULT_ROOM).strip()
        user = str(data.get("user") or DEFAULT_USER).strip()
        queue = data.get("queue") if isinstance(data.get("queue"), list) else []
        print(f"[chat] room={room} user={user} queue={len(queue)} text={text[:60]}", flush=True)

        from agent.cloud_tools import build_cloud_tools, drain_intents
        tools = build_cloud_tools(queue)
        try:
            svc = get_service(room, user)
            result = svc.chat(text, cloud_toolset=tools)
            intents = drain_intents(tools)
            self._json({
                "ok": result.mode != "error",
                "answer": result.answer,
                "steps": result.steps,
                "mode": result.mode,
                "error": result.error,
                "sub_agents": svc.use_sub_agents,
                "data_source": "cloud",
                "intents": intents,
            })
        except Exception as exc:
            self._json({"ok": False, "error": f"agent fail: {exc}", "intents": []}, 500)
        finally:
            drain_intents(tools)

    def log_message(self, fmt, *args):
        msg = args[1] if len(args) > 1 else ""
        if "/chat" in msg or "/health" in msg or "GET / " in msg or "GET /index.html" in msg:
            super().log_message(fmt, *args)


if __name__ == "__main__":
    print(f"KTV Agent COMBINED server", flush=True)
    print(f"  Static + AI API on ONE port", flush=True)
    print(f"  http://127.0.0.1:{PORT}/", flush=True)
    print(f"  http://127.0.0.1:{PORT}/health", flush=True)
    print(f"  http://127.0.0.1:{PORT}/chat  (POST)", flush=True)
    print(f"  Zero config: fetch('/chat') works from any origin", flush=True)

    # Quick /health probe to surface config errors at startup
    try:
        from agent.api_config import load_from_env
        cfg = load_from_env()
        print(f"  llm={'OK' if cfg.api_key else 'NOT CONFIGURED'}", flush=True)
    except Exception as e:
        print(f"  llm config: {e}", flush=True)

    ThreadingHTTPServer((HOST, PORT), CombinedHandler).serve_forever()
