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
from flask import Flask, request, jsonify, send_from_directory, Response, stream_with_context

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8510"))

app = Flask(__name__, static_folder=WEB_DIR, static_url_path="")

# Lazy Agent — one instance per (room, user) key
_service = None
_service_key = None
_DEFAULT_ROOM = ""
_DEFAULT_USER = "声场用户"


def _get_service(room=_DEFAULT_ROOM, user=_DEFAULT_USER, prefer_llm=True):
    global _service, _service_key
    key = (room, user)
    if _service is None or _service_key != key:
        from agent.ktv_agent import KTVAgentService
        _service = KTVAgentService(
            room_id=room,
            current_user=user,
            prefer_llm=prefer_llm,
            max_steps=10,
            use_sub_agents=True,
            cloud_mode=True,
        )
        _service_key = key
    return _service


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
    queue = data.get("queue") if isinstance(data.get("queue"), list) else []

    print(f"[chat] room={room} user={user} queue={len(queue)} text={text[:60]}", flush=True)

    from agent.cloud_tools import build_cloud_tools, drain_intents
    tools = build_cloud_tools(queue)
    try:
        svc = _get_service(room, user)
        result = svc.chat(text, cloud_toolset=tools)
        intents = drain_intents(tools)
        return jsonify({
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
        return jsonify({"ok": False, "error": str(exc), "intents": []}), 500
    finally:
        drain_intents(tools)


@app.route("/queue")
def queue_notice():
    return jsonify({"ok": False, "error": "queue lives in cloud ktv_room_queue"}), 410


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


# ---------- WorkBuddy API Proxy ----------
# Frontend calls /api/wb/* which Flask forwards to workbuddy.host
# This bypasses workbuddy's broken OPTIONS preflight handling (returns 403)

_WB_ORIGIN = "https://ktv-room.app.workbuddy.host"
_PROXY_HEADERS_FORWARD = {
    "authorization", "content-type", "apikey", "x-workbuddy-publishable-key",
    "x-request-id", "x-client-info",
}


@app.route("/api/wb/<path:wb_path>", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def proxy_workbuddy(wb_path):
    """Reverse proxy for WorkBuddy Cloud SDK API calls."""
    # Build upstream URL
    upstream = f"{_WB_ORIGIN}/{wb_path}"
    if request.query_string:
        upstream += "?" + request.query_string.decode("utf-8", errors="replace")

    # Forward selected headers (strip hop-by-hop + host/origin)
    fwd_headers = {}
    for k, v in request.headers:
        kl = k.lower()
        if kl in _PROXY_HEADERS_FORWARD or kl.startswith("x-"):
            fwd_headers[k] = v
    fwd_headers["Host"] = "ktv-room.app.workbuddy.host"

    body = request.get_data() if request.method != "GET" else None

    try:
        req = urllib.request.Request(upstream, data=body, headers=fwd_headers, method=request.method)
        resp = urllib.request.urlopen(req, timeout=30)
        status = resp.status
        upstream_body = resp.read()
        upstream_headers = dict(resp.headers)
    except urllib.error.HTTPError as e:
        status = e.code
        upstream_body = e.read() if hasattr(e, "read") else b""
        upstream_headers = dict(e.headers) if hasattr(e, "headers") else {}
    except Exception as e:
        return jsonify({"error": f"proxy upstream error: {e}"}), 502

    # Build response — forward body + safe headers
    skip_hop = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
                "te", "trailers", "transfer-encoding", "upgrade", "content-encoding",
                "server", "date", "access-control-allow-origin", "set-cookie"}
    out_headers = {}
    for k, v in upstream_headers.items():
        if k.lower() not in skip_hop:
            out_headers[k] = v

    # Always add CORS headers (Flask already handles OPTIONS via after_request too)
    out_headers["Access-Control-Allow-Origin"] = "*"

    return Response(upstream_body, status=status, headers=out_headers)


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
