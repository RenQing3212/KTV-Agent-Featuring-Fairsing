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
            max_steps=8,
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
        queue = data.get("queue") if isinstance(data.get("queue"), list) else []
        print(f"[chat] room={room} user={user} queue={len(queue)} text={text[:60]}", flush=True)

        from agent.cloud_tools import build_cloud_tools, drain_intents
        tools = build_cloud_tools(queue)
        try:
            svc = get_service(room, user)
            result = svc.chat(text, cloud_toolset=tools)
            intents = drain_intents(tools)
            # steps 里可能有 AgentToolExecutionError 等不可序列化对象，全部 str() 化
            safe_steps = []
            try:
                for s in (result.steps or []):
                    safe_steps.append({
                        "title": str(s.get("title", "") or "")[:120],
                        "content": str(s.get("content", "") or "")[:200],
                        "observation": str(s.get("observation", "") or "")[:300],
                        "final": bool(s.get("final", False)),
                        "error": str(s.get("error", "") or "")[:200],
                    })
            except Exception:
                safe_steps = []
            self._json({
                "ok": result.mode != "error",
                "answer": str(result.answer or "")[:500],
                "steps": safe_steps,
                "mode": result.mode,
                "error": str(result.error or "")[:300],
                "sub_agents": svc.use_sub_agents,
                "data_source": "cloud",
                "intents": intents,
            })
        except Exception as exc:
            self._json({"ok": False, "error": f"agent fail: {exc}", "intents": []}, 500)
        finally:
            drain_intents(tools)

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

    # === FairSing /schedule (mirrors wsgi.py's schedule route) ===
    def _parse_ts(self, s):
        if not s:
            return None
        try:
            from datetime import datetime
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None

    def _assign_real_rounds(self, records):
        if not records:
            return {}, 0
        rounds_by_user = {}
        round_no = 1
        seen = set()
        for r in records:
            uid = str(r.get("user_id") or "")
            if not uid:
                continue
            if uid in seen:
                round_no += 1
                seen.clear()
            rounds_by_user[uid] = round_no
            seen.add(uid)
            r["round_no"] = round_no
        return rounds_by_user, round_no

    def _build_stats_from_cloud(self, members, queue, records, scheduled_id):
        from datetime import datetime, timezone
        # 统一用 aware now（本地时区），避免和 ISO +08:00 时间戳相减时报 TypeError
        now = datetime.now().astimezone()
        earliest_pending, pending_counts = {}, {}
        for q in queue:
            uid = str(q.get("user_id") or q.get("owner_id") or "")
            if not uid:
                continue
            if str(q.get("status", "pending")) not in ("pending", "waiting"):
                continue
            pending_counts[uid] = pending_counts.get(uid, 0) + 1
            created = q.get("created_at")
            if created:
                prev = earliest_pending.get(uid)
                if not prev or str(created) < str(prev):
                    earliest_pending[uid] = str(created)

        # 用 _assign_real_rounds 推断轮次，再计算每位用户 sung_in_current_round
        _, round_no = self._assign_real_rounds(records)
        rounds_by_user = {}
        for r in records:
            uid = str(r.get("user_id") or "")
            rn = r.get("round_no")
            if uid and rn is not None and uid not in rounds_by_user:
                rounds_by_user[uid] = rn

        stats = []
        for m in members:
            uid = str(m.get("id") or m.get("user_id") or "")
            if not uid:
                continue
            name = m.get("name") or m.get("display_name") or uid
            status = m.get("status", "active")
            joined_at = m.get("joined_at") or m.get("created_at")
            user_records = [r for r in records if str(r.get("user_id") or "") == uid]
            total = len(user_records)
            last_sung_at = (user_records[0].get("sung_at") or user_records[0].get("created_at")) if user_records else None
            earliest_pending_created = earliest_pending.get(uid)
            anchor = earliest_pending_created
            if anchor and last_sung_at:
                pending_dt = self._parse_ts(anchor)
                last_dt = self._parse_ts(last_sung_at)
                if pending_dt and last_dt and last_dt >= pending_dt:
                    anchor = last_sung_at
            anchor_dt = self._parse_ts(anchor)
            wait_minutes = 0
            if anchor_dt:
                wait_minutes = max(0, int((now - anchor_dt).total_seconds() // 60))
            pending = pending_counts.get(uid, 0)
            # 当前轮 = round_no=1（最新），该用户最新演唱轮次也在当前轮则 True
            sung_this_round = (rounds_by_user.get(uid) == 1) if rounds_by_user else False
            stats.append({
                "user_id": uid, "name": name, "status": status,
                "total_sings": total, "wait_minutes": wait_minutes,
                "last_sung_at": last_sung_at,
                "earliest_pending_at": earliest_pending_created,
                "pending_songs": pending, "sung_in_current_round": sung_this_round,
                "is_scheduled": str(scheduled_id or "") == uid,
                "_anchor": anchor or "",
            })
        return stats

    def _fair_sort_key(self, item):
        return (
            1 if item["is_scheduled"] else 0,
            item["total_sings"],
            -item["wait_minutes"],
            item.get("earliest_pending_at") or "~",
            item["user_id"],
        )

    def _explain(self, candidate, candidates):
        parts = []
        min_total = min((c["total_sings"] for c in candidates), default=0)
        if candidate["total_sings"] == min_total:
            parts.append(f"演唱次数最少（{candidate['total_sings']} 首）")
        same_level = [c for c in candidates if c["total_sings"] == candidate["total_sings"]]
        max_wait = max((c["wait_minutes"] for c in same_level), default=0)
        if candidate["wait_minutes"] == max_wait and len(same_level) > 1:
            parts.append(f"同次数里等待最久（{candidate['wait_minutes']} 分钟）")
        return "，".join(parts) if parts else "按稳定顺序排到队首"

    def _build_demo_steps(self, all_stats, candidates, skipped, top):
        steps = []
        stat_rows = []
        for s in all_stats:
            stat_rows.append({
                "name": s["name"], "status": s["status"],
                "total_sings": s["total_sings"], "wait_minutes": s["wait_minutes"],
                "pending_songs": s["pending_songs"],
            })
        steps.append({"step": 1, "title": "收集数据",
                      "desc": f"房间共 {len(all_stats)} 位成员，每位的演唱次数、等待时间、待唱歌曲数如下",
                      "type": "stats", "rows": stat_rows})
        if skipped or len(candidates) != len(all_stats):
            steps.append({"step": 2, "title": "筛选候选人",
                          "desc": f"排除 {len(skipped)} 位不参与调度的成员 → 剩余 {len(candidates)} 位候选人",
                          "type": "filter", "skipped": skipped,
                          "candidate_names": [c["name"] for c in candidates]})
        current = list(candidates)
        step_no = 3
        if len(candidates) > 1:
            min_sings = min(c["total_sings"] for c in candidates)
            g_pass = [c for c in candidates if c["total_sings"] == min_sings]
            g_elim = [c for c in candidates if c["total_sings"] > min_sings]
            steps.append({"step": step_no, "title": "规则 1 · 演唱次数少优先",
                          "desc": f"已唱 {min_sings} 首 → 通过；{len(g_elim)} 人因次数更多淘汰",
                          "type": "rule", "rule_text": "total_sings 升序",
                          "pass": [c["name"] for c in g_pass], "elim": [c["name"] for c in g_elim]})
            current = g_pass; step_no += 1
        if len(current) > 1:
            max_wait = max(c["wait_minutes"] for c in current)
            g_pass = [c for c in current if c["wait_minutes"] == max_wait]
            g_elim = [c for c in current if c["wait_minutes"] < max_wait]
            steps.append({"step": step_no, "title": "规则 2 · 等待时间久优先",
                          "desc": f"等待 {max_wait} 分钟 → 通过；{len(g_elim)} 人等待较短淘汰",
                          "type": "rule", "rule_text": "wait_minutes 降序",
                          "pass": [c["name"] for c in g_pass], "elim": [c["name"] for c in g_elim]})
            current = g_pass; step_no += 1
        top_final = current[0] if current else top
        steps.append({"step": step_no, "title": "✓ 下一位",
                      "desc": f"经过 FairSing 规则比较，{top_final['name']} 胜出",
                      "type": "result", "winner": top_final["name"],
                      "reason": top_final.get("reason", "")})
        return steps

    def _handle_schedule(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception as exc:
            self._json({"ok": False, "error": f"bad json: {exc}"}, 400)
            return
        members = data.get("members") or []
        queue = data.get("queue") or []
        records = list(data.get("records") or [])
        scheduled_id = data.get("scheduled_user_id") or None
        current_singer_id = data.get("current_singer_id") or None
        exclude_ids = set()
        if scheduled_id:
            exclude_ids.add(str(scheduled_id))
        if current_singer_id:
            exclude_ids.add(str(current_singer_id))
        elif queue:
            q0 = str(queue[0].get("user_id") or "")
            if q0:
                exclude_ids.add(q0)
        _, round_no = self._assign_real_rounds(records)
        stats = self._build_stats_from_cloud(members, queue, records, scheduled_id)
        candidates, skipped = [], []
        for s in stats:
            if s["status"] != "active":
                skipped.append({"name": s["name"], "reason": "已离开房间", "user_id": s["user_id"]})
            elif s["user_id"] in exclude_ids:
                skipped.append({"name": s["name"], "reason": "正在唱或已安排", "user_id": s["user_id"]})
            elif s["pending_songs"] <= 0:
                skipped.append({"name": s["name"], "reason": "没有待唱歌曲", "user_id": s["user_id"]})
            else:
                candidates.append(s)
        candidates.sort(key=self._fair_sort_key)
        for i, c in enumerate(candidates, 1):
            c["rank"] = i
            c["reason"] = self._explain(c, candidates)

        if not candidates:
            fallback_singer = None
            for q in queue:
                uid = str(q.get("user_id") or q.get("owner_id") or "")
                if uid:
                    fname = uid
                    for m in members:
                        if str(m.get("id") or m.get("user_id") or "") == uid:
                            fname = m.get("name") or uid
                            break
                    fallback_singer = {
                        "user_id": uid, "name": fname, "total_sings": 0,
                        "pending_songs": 1, "wait_minutes": 0, "rank": 1,
                        "reason": "队列里只剩这位成员有歌（公平轮麦暂无人可选，按 FIFO）",
                        "status": "active",
                    }
                    break
            if fallback_singer:
                self._json({
                    "ok": True, "next_singer": fallback_singer, "order": [fallback_singer],
                    "skipped": skipped, "round_no": round_no,
                    "message": f"暂时安排不了下一位，按 FIFO 显示队列第一位：{fallback_singer['name']}",
                    "demo_steps": [{
                        "step": 1, "title": "候选人筛选", "type": "filter",
                        "desc": "公平轮麦规则下暂时无人可选 → 按 FIFO 取队列第一位",
                        "skipped": skipped, "candidate_names": [fallback_singer["name"]],
                    }, {
                        "step": 2, "title": "✓ 下一位", "type": "result",
                        "desc": f"{fallback_singer['name']}（FIFO 兜底）",
                        "winner": fallback_singer["name"],
                        "reason": fallback_singer.get("reason", ""),
                    }],
                })
                return
            self._json({"ok": False, "next_singer": None, "order": [], "skipped": skipped,
                        "round_no": round_no, "message": "暂时安排不了下一位：房间里没有人有待唱歌曲。"})
            return

        top = candidates[0]
        demo_steps = self._build_demo_steps(stats, candidates, skipped, top)
        self._json({
            "ok": True, "next_singer": top,
            "order": [{k: v for k, v in c.items() if not k.startswith("_")} for c in candidates],
            "skipped": skipped, "round_no": round_no,
            "message": (f"下一位是 {top['name']}：已唱 {top['total_sings']} 首，"
                        f"等待 {top['wait_minutes']} 分钟。{top.get('reason', '')}"),
            "demo_steps": demo_steps,
        })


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
