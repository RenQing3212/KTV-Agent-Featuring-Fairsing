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


def _coerce_val(val):
    """Convert Supabase query string values to proper Python types."""
    if not isinstance(val, str):
        return val
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", ""):
        return None
    if val.isdigit() or (val.startswith("-") and val[1:].isdigit()):
        return int(val)
    try:
        return float(val)
    except ValueError:
        return val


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

    # === WorkBuddy Cloud SDK proxy (routes to local SQLite) ===
    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            return json.loads(raw) if raw else {}
        except Exception:
            return {}

    @staticmethod
    def _parse_rest_table_and_query(wb_path: str, query_string: str):
        """Extract table name, filters, limit, order from Supabase-style REST URL.

        Returns (table, filters, select_fields, limit, order).
        """
        table = ""
        rest_idx = wb_path.find("/rest/")
        if rest_idx >= 0:
            after_rest = wb_path[rest_idx + len("/rest/"):]
            table = after_rest.split("/")[0]

        filters = {}
        select_fields = None
        limit_val = None
        order_val = None
        if query_string:
            from urllib.parse import parse_qsl, unquote
            for key, val in parse_qsl(query_string, keep_blank_values=True):
                key = unquote(key); val = unquote(val)
                if key == "select":
                    select_fields = val
                    continue
                if key == "limit":
                    limit_val = int(val) if val.isdigit() else val
                    continue
                if key == "order":
                    if "." in val:
                        col, _, dir_ = val.partition(".")
                        order_val = {col: {"ascending": dir_.lower() != "desc"}}
                    else:
                        order_val = val
                    continue
                # Column filters: col=eq.value, col=gte.value, etc.
                if "." in val:
                    _, _, real_val = val.partition(".")
                    filters[key] = _coerce_val(real_val)
                else:
                    filters[key] = _coerce_val(val)

        return table, filters, select_fields, limit_val, order_val

    def _proxy_wb(self, method: str):
        """Dispatch /api/wb/* requests to local ktv_local_store / ktv_local_auth.

        WorkBuddy SDK uses Supabase REST format:
          POST   /.cloud/database/rest/{table}  body={pure data fields}            — insert
          PATCH  /.cloud/database/rest/{table}?id=eq.5  body={fields to update}   — update
          DELETE /.cloud/database/rest/{table}?id=eq.5                           — delete
          GET    /.cloud/database/rest/{table}?select=*&col=eq.value              — select
        ktv_local_store expects a normalized JSON body with explicit table/data/query keys.
        """
        u = urlparse(self.path)
        wb_path = u.path[len("/api/wb/"):] if u.path.startswith("/api/wb/") else u.path

        # OPTIONS preflight
        if method == "OPTIONS":
            self.send_response(204)
            self._cors()
            self.end_headers()
            return

        body = self._read_body()

        try:
            # Database REST
            if ".cloud/database/rest" in wb_path or wb_path.endswith("/database/rest") or "/rest/" in wb_path:
                from ktv_local_store import handle_database_rest

                # Extract table name + filters from URL
                table, filters, select_fields, limit_val, order_val = self._parse_rest_table_and_query(wb_path, u.query)

                # Build normalized request body for ktv_local_store
                norm = {"table": table}

                if method == "GET":
                    norm["select"] = select_fields or "*"
                    if filters:
                        norm["eq"] = filters
                    if limit_val is not None:
                        norm["limit"] = limit_val
                    if order_val is not None:
                        norm["order"] = order_val
                elif method == "DELETE":
                    norm["delete"] = True
                    if filters:
                        norm["eq"] = filters
                elif method in ("POST", "PUT", "PATCH"):
                    if method == "POST" and not filters:
                        norm["data"] = body
                        norm["select"] = True
                    else:
                        norm["updates"] = body
                        if filters:
                            norm["eq"] = filters
                        norm["select"] = True

                resp_data = handle_database_rest(norm)
                self._wb_response(resp_data)
                return

            # Auth: /.cloud/auth/v1/*
            if ".cloud/auth" in wb_path or "/auth/" in wb_path:
                from ktv_local_auth import handle_auth, _extract_session_from_response
                auth_path = wb_path.split(".cloud/auth/", 1)[-1] if ".cloud/auth/" in wb_path else wb_path.split("/auth/", 1)[-1]
                headers = {k: v for k, v in self.headers.items()}
                resp_data = handle_auth(auth_path, body, headers)
                self._wb_response(resp_data, session_token=_extract_session_from_response(resp_data))
                return

            # storage, llm — return empty success
            self._wb_response({"data": None, "error": None})
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._wb_response({"data": None, "error": {"code": "internal_error", "message": str(e)}}, status=500)

    def _wb_response(self, data: dict, status=200, session_token: str | None = None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, x-wb-webapp-access-key")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, PATCH, OPTIONS")
        if session_token:
            self.send_header("Set-Cookie", f"wb_session={session_token}; HttpOnly=False; SameSite=Lax; Path=/")
        self.end_headers()
        self.wfile.write(body)

    # === Routing ===
    def _is_wb_path(self) -> bool:
        return self.path.startswith("/api/wb")

    def do_OPTIONS(self):
        if self._is_wb_path():
            self._proxy_wb("OPTIONS")
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self._is_wb_path():
            self._proxy_wb("GET")
            return
        u = urlparse(self.path)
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
        super().do_GET()

    def do_POST(self):
        if self._is_wb_path():
            self._proxy_wb("POST")
            return
        u = urlparse(self.path)
        if u.path == "/schedule":
            self._handle_schedule()
            return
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
        print(f"[chat] room={room} user={user} text={text[:60]}", flush=True)

        # 2026-12-25 Phase 2: 统一到 KTVAgentService + 单 Agent + 14 个真实 DB 工具
        # 不再用 build_cloud_tools / drain_intents (旧 intent 路径已删除)
        try:
            from agent.ktv_agent import KTVAgentService
            svc = KTVAgentService(
                room_id=room,
                current_user=user,
                prefer_llm=True,
                max_steps=10,
                use_sub_agents=False,
                cloud_mode=True,
            )
            result = svc.chat(text)
            self._json({
                "ok": result.mode != "error",
                "answer": result.answer,
                "steps": result.steps,
                "mode": result.mode,
                "error": result.error,
                "data_source": "ktv_local_store (真实 DB, Agent 直接执行)",
            })
        except Exception as exc:
            import traceback; traceback.print_exc()
            self._json({"ok": False, "error": f"agent fail: {exc}"}, 500)

    def do_PUT(self):
        if self._is_wb_path():
            self._proxy_wb("PUT")
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def do_DELETE(self):
        if self._is_wb_path():
            self._proxy_wb("DELETE")
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def do_PATCH(self):
        if self._is_wb_path():
            self._proxy_wb("PATCH")
            return
        self._json({"ok": False, "error": "not found"}, 404)

    def log_message(self, fmt, *args):
        msg = args[1] if len(args) > 1 else ""
        if "/chat" in msg or "/health" in msg or "/schedule" in msg or "GET / " in msg or "GET /index.html" in msg:
            super().log_message(fmt, *args)

    # === FairSing /schedule (统一算法源: agent/fairsing.py) ===
    # 2026-12-25 Phase 2: 删除内嵌算法，改为调用统一模块
    def _handle_schedule(self):
        from agent.fairsing import run_fairsing
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception as exc:
            self._json({"ok": False, "error": f"bad json: {exc}"}, 400)
            return
        result = run_fairsing(
            members=data.get("members") or [],
            queue=data.get("queue") or [],
            records=list(data.get("records") or []),
            scheduled_user_id=data.get("scheduled_user_id") or None,
            current_singer_id=data.get("current_singer_id") or None,
        )
        self._json(result)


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
