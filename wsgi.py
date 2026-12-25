"""KTV Agent Flask server — Render-ready, single-port.

Static frontend (web/) + AI chat API (/chat, /health) on one port.
Zero config for Render: render.yaml tells it to run gunicorn wsgi:app.

Local dev:
    python wsgi.py            # Flask dev server on :8510

Render deploy:
    - Clone repo, Render detects render.yaml
    - Env var DEEPSEEK_API_KEY (and optional DEEPSEEK_API_BASE)
    - Auto-builds with requirements.txt + runs gunicorn
"""

from __future__ import annotations

import json, os, re, threading, urllib.request, urllib.error
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, Response, stream_with_context

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8510"))

app = Flask(__name__, static_folder=WEB_DIR, static_url_path="")

# 请求级 Agent：每次 /chat 新建 KTVAgentService
# cloud_mode 下 ktv_agent.chat() 内部每次都 build_agent()，
# KTVAgentService 本身极轻量（只有 room_id/current_user/cloud_mode 几个字段），
# 无跨请求状态，无需全局缓存。这样彻底避免多用户/多请求间的实例切换风险。
_DEFAULT_ROOM = ""
_DEFAULT_USER = "声场用户"


# ---------- API ----------

@app.route("/health")
def health():
    try:
        from agent.api_config import load_from_env
        cfg = load_from_env()
        has_key = bool(cfg.api_key)
        base = (cfg.api_base or "")
    except Exception:
        has_key, base = False, ""
    return jsonify({
        "ok": True,
        "service": "ktv-chat-api",
        "version": "4.0-flask-render",
        "llm_configured": has_key,
        "api_base": base,
        "server_mode": "flask_render_single_port",
        "data_source": "cloud",
    })


@app.route("/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        return jsonify({"ok": False, "error": "bad json"}), 400

    text = str((data.get("text") or "")).strip()
    if not text:
        return jsonify({"ok": False, "error": "text empty"}), 400

    room = str(data.get("room") or _DEFAULT_ROOM).strip()
    user = str(data.get("user") or _DEFAULT_USER).strip()

    print(f"[chat] room={room} user={user} text={text[:80]}", flush=True)

    from agent.ktv_agent import KTVAgentService
    try:
        # 请求级实例 + 每次 chat() 内部新建 Agent, 完全隔离
        svc = KTVAgentService(
            room_id=room,
            current_user=user,
            prefer_llm=True,
            max_steps=10,
            use_sub_agents=False,  # 单 Agent 架构, 默认关闭子 Agent
            cloud_mode=True,       # 云端模式: 工具直接操作 ktv_local_store 真实 DB
        )
        result = svc.chat(text)

        # 2026-12-25 移植远端 972ad14 修复:
        # 前端读 s.tool_calls[].name 和 s.step, 但 extract_steps 返回的字段名不一致。
        # 加一层 safe_steps 清洗, 把 tool_calls 数组和 step 编号加回去。
        safe_steps = []
        try:
            for s in (result.steps or []):
                # extract_steps() 返回 {tool_calls, observations, step, final, error}
                # 前端期待 {title, content, observation, final, error, tool_calls, step}
                tool_calls = s.get("tool_calls") or []
                title = tool_calls[0].get("name", "") if tool_calls else ""
                title = title or ("final_answer" if s.get("final") else "")
                # content: 把所有 tool_call arguments 拼成可读文本
                content_parts = []
                for tc in tool_calls:
                    name = tc.get("name", "")
                    args = tc.get("arguments") or tc.get("args") or {}
                    if args:
                        content_parts.append(str(args))
                content = " | ".join(content_parts)
                obs = s.get("observations") or s.get("observation") or ""
                # tool_calls 里 arguments 可能不可序列化，单独清洗
                safe_calls = []
                for tc in tool_calls:
                    safe_calls.append({
                        "name": str(tc.get("name", "") or "")[:80],
                        "arguments": str(tc.get("arguments", "") or "")[:300],
                    })
                safe_steps.append({
                    "step": s.get("step", len(safe_steps) + 1),
                    "title": str(title)[:120],
                    "content": str(content)[:300],
                    "observation": str(obs)[:400],
                    "final": bool(s.get("final", False)),
                    "error": str(s.get("error", "") or "")[:200],
                    "tool_calls": safe_calls,  # 前端读 s.tool_calls[].name
                })
        except Exception:
            safe_steps = []

        return jsonify({
            "ok": result.mode != "error",
            "answer": result.answer,
            "steps": safe_steps,
            "mode": result.mode,
            "error": result.error,
            "data_source": "ktv_local_store (真实 DB, Agent 直接执行)",
        })
    except Exception as exc:
        import traceback; traceback.print_exc()
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/queue")
def queue_notice():
    return jsonify({"ok": False, "error": "queue lives in cloud ktv_room_queue"}), 410


# ---------- FairSing Scheduler (统一算法源: agent/fairsing.py) ----------
# 2026-12-25 Phase 2: 算法从 wsgi.py 内嵌迁移到 agent/fairsing.py。
# 行为完全等价（wsgi 内嵌实现就是 fairsing.py 的逐行拷贝），此处仅转发。
# 前端 POST 当前房间快照 (members, queue, records, state) 拿到公平排序结果。

@app.route("/schedule", methods=["POST"])
def schedule():
    """Run FairSing on a cloud snapshot and return the true next singer.

    Request body:
        members: list of room members [{id, name, status, joined_at}]
        queue:   list of queue items [{user_id, status, created_at}]
        records: list of singing records [{user_id, sung_at, created_at}]
                 records 应已按时间倒序（最新先），round_no 由服务端推断
        scheduled_user_id: who is already scheduled but hasn't sung yet (str|None)
        current_singer_id: 前端直接传正在唱的人的 user_id（QUEUE[0].owner_id）

    Response:
        {ok, next_singer, order, skipped, round_no, message, demo_steps}
    """
    from agent.fairsing import run_fairsing

    data = request.get_json(force=True, silent=True) or {}
    members = data.get("members") or []
    queue = data.get("queue") or []
    records = list(data.get("records") or [])
    scheduled_id = data.get("scheduled_user_id") or None
    current_singer_id = data.get("current_singer_id") or None

    result = run_fairsing(
        members=members,
        queue=queue,
        records=records,
        scheduled_user_id=scheduled_id,
        current_singer_id=current_singer_id,
    )
    return jsonify(result)




@app.route("/cleanup-room/<room_code>", methods=["POST"])
def cleanup_room(room_code):
    """Auto-destroy room when all members have left (no active members).

    Called by frontend on leaveRoom(). Checks ktv_room_members for active=true.
    If zero active members remain, cascading-deletes from all room tables.
    Returns {cleaned: true/false, reason: str}.
    """
    code = str(room_code or "").strip().upper()
    if not code:
        return jsonify({"cleaned": False, "reason": "no room_code"}), 400

    from ktv_local_store import _conn

    conn = _conn()
    try:
        active = conn.execute(
            "SELECT COUNT(*) FROM ktv_room_members WHERE room_code=? AND active=1",
            [code],
        ).fetchone()[0]
        if active > 0:
            return jsonify({"cleaned": False, "reason": f"{active} active members remain", "active": active})

        # No active members — destroy everything for this room
        conn.execute("DELETE FROM ktv_room_queue WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_room_events WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_room_members WHERE room_code=?", [code])
        conn.execute("DELETE FROM ktv_rooms WHERE room_code=?", [code])
        conn.commit()
        return jsonify({"cleaned": True, "reason": "all members left, room destroyed"})
    except Exception as e:
        return jsonify({"cleaned": False, "reason": str(e)}), 500
    finally:
        conn.close()


# ---------- Static (SPA fallback + Range support) ----------

_HTML_CACHE_KEY = threading.Event()  # never set, used as marker


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_static(path):
    """Static file serving with HTML cache-busting + Range fallback."""
    if path == "":
        return _serve_file("index.html")
    # Only serve known static files
    allowed = {".html", ".js", ".css", ".json", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".map"}
    ext = os.path.splitext(path)[1].lower()
    if ext not in allowed:
        # SPA fallback
        return _serve_file("index.html")
    full = os.path.join(WEB_DIR, path)
    if os.path.isfile(full):
        resp = send_from_directory(WEB_DIR, path, conditional=True)
        # Bust cache for HTML
        if ext == ".html":
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return resp
    return _serve_file("index.html")  # SPA fallback


def _serve_file(name):
    resp = send_from_directory(WEB_DIR, name, conditional=True)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Accept-Ranges"] = "bytes"
    return resp


# ---------- Local KTV Storage (replaces WorkBuddy Cloud) ----------
# 原 proxy 转发到 workbuddy.host 已被其"链接已失效"取消，
# 现在 Flask 内置 SQLite 存储 + WorkBuddy SDK 兼容层，
# 前端 SDK endpoint 和调用方式完全不变。

@app.route("/api/wb/<path:wb_path>", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def proxy_workbuddy(wb_path):
    """Intercept WorkBuddy Cloud SDK calls — dispatch to local SQLite handlers.

    SDK uses Supabase REST format:
      POST   /.cloud/database/rest/{table}?select=*  body={pure data fields}   — insert
      PATCH  /.cloud/database/rest/{table}?id=eq.5   body={fields to update}   — update
      DELETE /.cloud/database/rest/{table}?id=eq.5                            — delete
      GET    /.cloud/database/rest/{table}?select=*&col=eq.value               — select

    We parse table name from URL path + filters from query string, then normalize
    to ktv_local_store's expected format {table, data/updates, eq, select}.
    """
    if request.method == "OPTIONS":
        return _make_wb_response({"data": None, "error": None})

    try:
        body = request.get_json(force=True, silent=True) or {}
    except Exception:
        body = {}
    headers = {k: v for k, v in request.headers}

    try:
        # Database REST — needs URL→table + query→filters parsing
        if ".cloud/database/rest" in wb_path or wb_path.endswith("/database/rest") or "/rest/" in wb_path:
            from ktv_local_store import handle_database_rest
            from urllib.parse import parse_qsl, unquote

            # Extract table name from URL path (segment after "/rest/")
            table = ""
            rest_idx = wb_path.find("/rest/")
            if rest_idx >= 0:
                after_rest = wb_path[rest_idx + len("/rest/"):]
                table = after_rest.split("/")[0]

            # Parse query string: Supabase uses "col=op.value" format (e.g. room_code=eq.123456)
            filters = {}       # eq-style column filters
            select_fields = None
            limit_val = None
            order_val = None
            query_string = request.query_string.decode("utf-8") if request.query_string else ""
            for key, val in parse_qsl(query_string, keep_blank_values=True):
                key = unquote(key); val = unquote(val)
                if key == "select":
                    select_fields = val
                    continue
                if key == "limit":
                    limit_val = int(val) if val.isdigit() else val
                    continue
                if key == "order":
                    # Supabase format: order=col.desc or order=col.asc
                    if "." in val:
                        col, _, dir_ = val.partition(".")
                        order_val = {col: {"ascending": dir_.lower() != "desc"}}
                    else:
                        order_val = val
                    continue
                # Everything else = column filter (col=eq.value, col=gte.value, etc.)
                if "." in val:
                    _, _, real_val = val.partition(".")
                    filters[key] = _coerce_val(real_val)
                else:
                    filters[key] = _coerce_val(val)

            # Build normalized request body for ktv_local_store
            norm = {"table": table}
            method = request.method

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
                    # INSERT: body carries pure data, SDK chains .insert().select()
                    norm["data"] = body
                    norm["select"] = True
                else:
                    # UPDATE (PATCH/PUT with filters)
                    norm["updates"] = body
                    if filters:
                        norm["eq"] = filters
                    norm["select"] = True

            resp_data = handle_database_rest(norm)
            return _make_wb_response(resp_data)

        if ".cloud/auth" in wb_path or "/auth/" in wb_path:
            from ktv_local_auth import handle_auth, _extract_session_from_response
            auth_path = wb_path.split(".cloud/auth/", 1)[-1] if ".cloud/auth/" in wb_path else wb_path.split("/auth/", 1)[-1]
            resp_data = handle_auth(auth_path, body, headers)
            session_token = _extract_session_from_response(resp_data)
            return _make_wb_response(resp_data, session_token=session_token)

        # storage, llm — stub
        return _make_wb_response({"data": None, "error": None})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return _make_wb_response({"data": None, "error": {"code": "internal_error", "message": str(e)}}, status=500)


def _coerce_val(val):
    """Convert Supabase query string values to proper Python types.

    SDK sends all query values as strings: 'true', 'false', 'null', '123', 'abc'
    but ktv_local_store compares against real DB types (INTEGER, BOOLEAN, TEXT).
    """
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


def _make_wb_response(data: dict, status=200, session_token: str | None = None):
    """Build WorkBuddy-compatible JSON response."""
    resp = jsonify(data)
    resp.status_code = status
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, x-wb-webapp-access-key"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, PATCH, OPTIONS"
    # Set-Cookie for session if present — SDK reads it from response cookie
    if session_token:
        resp.set_cookie("wb_session", session_token, httponly=False, samesite="Lax")
    return resp


# ---------- CORS (for local dev only — on Render same origin) ----------

@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    return resp


if __name__ == "__main__":
    # Local dev server
    print(f"KTV Agent Flask — static + AI API on ONE port")
    print(f"  Local:    http://127.0.0.1:{PORT}/")
    print(f"  Health:    http://127.0.0.1:{PORT}/health")
    print(f"  Chat(POST): http://127.0.0.1:{PORT}/chat")
    print(f"  Render:    gunicorn wsgi:app  (see render.yaml)")
    try:
        from agent.api_config import load_from_env
        cfg = load_from_env()
        print(f"  llm={'OK' if cfg.api_key else 'NOT CONFIGURED'}")
    except Exception as e:
        print(f"  llm config: {e}")
    app.run(host=HOST, port=PORT, debug=False)
