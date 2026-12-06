"""自然语言点歌 HTTP API（给 web/index.html 的对话窗调用）。

独立于 app.py 的 Streamlit 逻辑，避免两套 UI 互相干扰。
只依赖标准库 http.server，业务全部复用 agent.ktv_agent.KTVAgentService。

启动：
    python agent_chat_api.py            # 默认 127.0.0.1:8511
    python agent_chat_api.py 8520       # 自定义端口

接口：
    GET  /health              健康检查（mode / 子agent / 房间）
    POST /chat                 {text, room_id?, user?} -> {answer, steps, mode, error, queue}
    GET  /queue?room_id=1      -> 当前数据库队列（前端对话后可刷新队列）

注意：服务与前端页面共享同一个 data/ktv.db，后端 Agent 点歌后前端能读到。
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8511
ROOM = 1
DEFAULT_USER = "林同学"

# 延迟导入：让 /health 在 smolagents 未装时也能返回
_service = None
_service_key = None


def get_service(room_id: int, user: str, use_sub_agents: bool = True):
    """按 (room, user) 复用 Agent 实例，避免每句话重建。"""
    global _service, _service_key
    key = (room_id, user)
    if _service is None or _service_key != key:
        from agent.ktv_agent import KTVAgentService

        _service = KTVAgentService(
            room_id=room_id,
            current_user=user,
            prefer_llm=True,
            max_steps=10,
            use_sub_agents=use_sub_agents,
        )
        _service_key = key
    return _service


def queue_snapshot(room_id: int) -> list[dict]:
    from database.models import list_queue

    try:
        rows = list_queue(room_id)
    except Exception:
        return []
    out = []
    for r in rows or []:
        out.append(
            {
                "id": r.get("id"),
                "title": r.get("song_title") or r.get("title") or "",
                "artist": r.get("artist") or "",
                "user": r.get("user_name") or "",
                "duration": r.get("duration") or 0,
            }
        )
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "KTVChatAPI/1.0"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Cache-Control", "no-store")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            try:
                from agent.api_config import load_from_env

                cfg = load_from_env()
                has_key = bool(cfg.api_key)
                base = cfg.api_base
            except Exception:
                has_key, base = False, ""
            self._json(
                {
                    "ok": True,
                    "service": "ktv-chat-api",
                    "llm_configured": has_key,
                    "api_base": base,
                    "room_id": ROOM,
                    "sub_agents": [
                        "song_finder",
                        "queue_manager",
                        "fair_scheduler",
                        "playback_controller",
                    ],
                }
            )
            return
        if u.path == "/queue":
            room = int(parse_qs(u.query).get("room_id", [ROOM])[0])
            q = queue_snapshot(room)
            self._json({"ok": True, "count": len(q), "queue": q})
            return
        self._json({"ok": False, "error": "not found"}, 404)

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
        room = int(data.get("room_id") or ROOM)
        user = (data.get("user") or DEFAULT_USER).strip()
        print(f"[chat] room={room} user={user} text={text[:60]}", flush=True)

        try:
            svc = get_service(room, user)
            result = svc.chat(text)
            payload = {
                "ok": True,
                "answer": result.answer,
                "steps": result.steps,
                "mode": result.mode,
                "error": result.error,
                "sub_agents": svc.use_sub_agents,
                "queue": queue_snapshot(room),
            }
            self._json(payload)
        except Exception as exc:
            self._json({"ok": False, "error": f"agent 调用失败: {exc}"}, 500)

    def log_message(self, fmt, *args):
        # 只打印 chat 相关，减少噪音
        if "/chat" in (args[1] if len(args) > 1 else ""):
            super().log_message(fmt, *args)


if __name__ == "__main__":
    print(f"KTV Chat API listening on http://127.0.0.1:{PORT}", flush=True)
    print(f"  GET  /health   POST /chat   GET /queue", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
