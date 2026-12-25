"""自然语言点歌 HTTP API（给 web/index.html 的 AI 对话窗调用）。

独立于 app.py 的 Streamlit 逻辑，避免两套 UI 互相干扰。
只依赖标准库 http.server；LLM 与子 Agent 复用 agent.ktv_agent.KTVAgentService。

数据链路（2026-12-06 统一后）
-----------------------------
正式前端是 web/index.html，房间队列的唯一权威数据源是云端表 ktv_room_queue。
本服务**不再**用本地 SQLite 的队列表：

- POST /chat 请求体带 {text, room, user, queue}
  - room: 云端房间号（6 位字符串）
  - user: 当前登录用户的显示名
  - queue: 前端从云端读到的队列快照
- Agent 用云端快照理解"当前队列里有什么"，用 cloud_tools 记录操作意图；
- 响应返回 {answer, steps, mode, intents, error}；
- 前端执行 intents，调用与手动点歌同一套 cloudQueue* 函数写入云端。

只读曲库（data/songs.json 派生的本地 songs 表）仍是本地查询，
它是静态参考数据，不涉及任何队列/用户状态。

启动：
    python agent_chat_api.py            # 默认 127.0.0.1:8511
    python agent_chat_api.py 8520       # 自定义端口

接口：
    GET  /health              健康检查（mode / 子agent / 数据源）
    POST /chat                 见上
    GET  /queue                已废弃：队列不再由本服务持有，返回说明
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HOST = "0.0.0.0"  # 同 WiFi 设备可直接访问；外网通过 cloudflared tunnel
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", "8511"))
DEFAULT_ROOM = ""
DEFAULT_USER = "声场用户"

# 延迟导入：让 /health 在 smolagents 未装时也能返回
_service = None
_service_key = None


def get_service(room: str, user: str, use_sub_agents: bool = False):
    """按 (room, user) 复用 Agent 实例，避免每句话重建。

    默认 use_sub_agents=False: 单 Agent + 全量 15 个工具，最稳定。
    子 Agent 模式 (True) 是 smolagents managed_agents 层级调度的加分项，
    但 KTV 场景里单 Agent 完全够用，且 token 消耗少、推理延迟低。
    需要权限隔离时才考虑子 Agent (比如某个子 Agent 只能查不能改)。
    """
    global _service, _service_key
    key = (room, user, use_sub_agents)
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


class Handler(BaseHTTPRequestHandler):
    server_version = "KTVChatAPI/2.0"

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

    @staticmethod
    def _redact(val: str) -> str:
        """health 端点不泄漏任何长得像密钥的值。

        正常 api_base 应该是 https://.../v1，若有人把 sk-xxxxx 这种 key
        误塞进来，这里把它打码成 sk-****xxxx。
        """
        if not val:
            return val
        if val.startswith("sk-") and len(val) >= 10:
            return val[:6] + "****" + val[-4:]
        if len(val) > 40 and all(c in "abcdefghijklmnopqrstuvwxyz0123456789-_" for c in val.lower()):
            return val[:6] + "****" + val[-4:]
        return val

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            try:
                from agent.api_config import load_from_env

                cfg = load_from_env()
                has_key = bool(cfg.api_key)
                base = self._redact(cfg.api_base)
            except Exception:
                has_key, base = False, ""
            self._json(
                {
                    "ok": True,
                    "service": "ktv-chat-api",
                    "version": "2.0-cloud",
                    "llm_configured": has_key,
                    "api_base": base,
                    "data_source": "cloud",
                    "queue_authority": "web/index.html -> ktv_room_queue",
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
            # 故意不返回本地队列：避免前端误把它当成云端队列同步
            self._json(
                {
                    "ok": False,
                    "error": "队列不再由 AI 服务持有；请从 web 前端读取云端 ktv_room_queue",
                },
                410,
            )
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
            self._json({"ok": False, "error": f"agent 调用失败: {exc}"}, 500)

    def log_message(self, fmt, *args):
        # 只打印 chat 相关，减少噪音
        if "/chat" in (args[1] if len(args) > 1 else ""):
            super().log_message(fmt, *args)


if __name__ == "__main__":
    print(f"KTV Chat API listening on http://{HOST}:{PORT}  (本机: http://127.0.0.1:{PORT})", flush=True)
    print("  GET  /health   POST /chat   (queue 由前端云端管理)", flush=True)
    print("  公网暴露: cloudflared tunnel --url http://127.0.0.1:8511", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
