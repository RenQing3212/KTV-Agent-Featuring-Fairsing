"""零依赖的 HTTP 中控 mock 服务。

用 Python 标准库 http.server 实现，不需要任何第三方包，直接：

    python scripts/mock_cps_server.py --port 8765
    # 可选鉴权：python scripts/mock_cps_server.py --token secret123

它实现了 HttpDeviceDriver 依赖的完整中控契约（见 cps/drivers/http_driver.py），
是把课程 demo 推向「接外设即用」的本地验证桩：
- 启动它 → 在 .env 里配 CPS_DRIVER=http + CPS_HTTP_BASE_URL=http://127.0.0.1:8765
- 刷新页面，设备面板的数据就来自这个 mock，点按钮会真实发 HTTP 请求
- 关掉 mock，UI 会降级到仿真数据（CPS_HTTP_FALLBACK 默认 true）

状态全部在内存里，重启即重置。默认房间 1 预置 4 台设备，与 SimulatorDriver 默认一致。
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

# 与 cps/driver_base.py 的 VALID_COMMANDS 保持一致（独立复制，避免引入项目依赖）
VALID_COMMANDS: dict[str, tuple[str, str]] = {
    "mic_idle": ("microphone", "idle"),
    "mic_use": ("microphone", "in_use"),
    "mic_mute": ("microphone", "muted"),
    "speaker_on": ("speaker", "online"),
    "speaker_off": ("speaker", "offline"),
    "speaker_mute": ("speaker", "muted"),
    "display_play": ("display", "playing"),
    "display_standby": ("display", "standby"),
    "display_menu": ("display", "menu"),
    "controller_reset": ("room_controller", "normal"),
    "controller_warn": ("room_controller", "warning"),
}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class CPSState:
    """线程安全的内存态：设备状态 + 事件历史。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._devices: dict[tuple[int, str], dict[str, Any]] = {}
        self._events: list[dict[str, Any]] = []
        self._event_seq = 0
        self._seed_room(1)

    # ------------------------------------------------------------------ seed

    def _seed_room(self, room_id: int) -> None:
        defaults: dict[str, tuple[str, str]] = {
            f"mic_{room_id}": ("microphone", "idle"),
            f"speaker_{room_id}": ("speaker", "online"),
            f"display_{room_id}": ("display", "standby"),
            f"controller_{room_id}": ("room_controller", "normal"),
        }
        for dev_id, (dev_type, state) in defaults.items():
            self._devices[(room_id, dev_id)] = {
                "device_id": dev_id,
                "room_id": room_id,
                "device_type": dev_type,
                "state": state,
                "message": None,
                "updated_at": _now(),
            }

    def _ensure_room(self, room_id: int) -> None:
        if (room_id, f"mic_{room_id}") not in self._devices:
            self._seed_room(room_id)

    # ------------------------------------------------------------------ reads

    def list_devices(self, room_id: int) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_room(room_id)
            return [
                dict(d)
                for (rid, _), d in sorted(self._devices.items())
                if rid == room_id
            ]

    def get_device(self, room_id: int, device_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._ensure_room(room_id)
            dev = self._devices.get((room_id, device_id))
            return dict(dev) if dev else None

    def list_events(self, room_id: int, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            evs = [e for e in reversed(self._events) if e["room_id"] == room_id]
            return [dict(e) for e in evs[:limit]]

    # ------------------------------------------------------------------ write

    def run_command(
        self, room_id: int, device_id: str, command: str
    ) -> dict[str, Any]:
        if command not in VALID_COMMANDS:
            return {
                "ok": False,
                "device_id": device_id,
                "command": command,
                "message": f"未知指令：{command}",
            }
        device_type, expected_state = VALID_COMMANDS[command]
        with self._lock:
            self._ensure_room(room_id)
            target = self._devices.get((room_id, device_id))
            if target is None:
                # 没指定具体设备时，找房间里第一个同类型设备
                for (rid, _), d in self._devices.items():
                    if rid == room_id and d["device_type"] == device_type:
                        target = d
                        break
            if target is None:
                return {
                    "ok": False,
                    "message": f"房间 {room_id} 里没有 {device_type} 设备。",
                }
            before = target["state"]
            target["state"] = expected_state
            target["updated_at"] = _now()
            self._event_seq += 1
            self._events.append(
                {
                    "id": self._event_seq,
                    "room_id": room_id,
                    "device_id": target["device_id"],
                    "command": command,
                    "before": before,
                    "after": expected_state,
                    "at": _now(),
                }
            )
            return {
                "ok": True,
                "device_id": target["device_id"],
                "before": before,
                "after": expected_state,
                "device_type": target["device_type"],
                "message": f"{target['device_type']} 状态已更新：{before} → {expected_state}",
            }


STATE = CPSState()


def make_handler(token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # 静音默认访问日志
            return

        # -------------------------------------------------------------- helpers

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self) -> bool:
            if not token:
                return True
            return self.headers.get("Authorization") == f"Bearer {token}"

        def _query(self) -> dict[str, list[str]]:
            return parse_qs(urlparse(self.path).query)

        # -------------------------------------------------------------- GET

        def do_GET(self) -> None:  # noqa: N802 (stdlib 命名)
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = self._query()

            # 所有端点（含 /health）都走鉴权：token 配错时 health_check 也会如实报错，
            # 避免"以为连上了中控其实读不到设备"的假象。
            if not self._authed():
                self._send_json(401, {"ok": False, "message": "鉴权失败：缺少或错误的 Bearer token"})
                return

            if path == "/health":
                self._send_json(200, {"ok": True, "service": "mock-cps", "time": _now()})
                return

            if path == "/devices":
                room_id = int(qs.get("room_id", ["1"])[0])
                self._send_json(200, {"ok": True, "devices": STATE.list_devices(room_id)})
                return

            if path == "/device":
                room_id = int(qs.get("room_id", ["1"])[0])
                device_id = qs.get("device_id", [None])[0]
                dev = STATE.get_device(room_id, device_id) if device_id else None
                if dev is None:
                    self._send_json(404, {"ok": False, "message": f"设备不存在：{device_id}"})
                else:
                    self._send_json(200, {"ok": True, "device": dev})
                return

            if path == "/events":
                room_id = int(qs.get("room_id", ["1"])[0])
                limit = int(qs.get("limit", ["20"])[0])
                self._send_json(200, {"ok": True, "events": STATE.list_events(room_id, limit)})
                return

            self._send_json(404, {"ok": False, "message": f"未知路径：{path}"})

        # -------------------------------------------------------------- POST

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            if not self._authed():
                self._send_json(401, {"ok": False, "message": "鉴权失败：缺少或错误的 Bearer token"})
                return

            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._send_json(400, {"ok": False, "message": "请求体不是合法 JSON"})
                return

            if path == "/command":
                room_id = int(body.get("room_id", 1))
                device_id = str(body.get("device_id", ""))
                command = str(body.get("command", ""))
                result = STATE.run_command(room_id, device_id, command)
                self._send_json(200 if result.get("ok") else 400, result)
                return

            self._send_json(404, {"ok": False, "message": f"未知路径：{path}"})

    return Handler


def make_server(port: int = 8765, token: str = "") -> ThreadingHTTPServer:
    """构造一个可在测试线程里启动的服务器实例（port=0 让 OS 分配空闲端口）。"""
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(token))
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="零依赖 HTTP 中控 mock 服务")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--token", default="", help="可选 Bearer 鉴权令牌")
    args = parser.parse_args()

    server = make_server(args.port, args.token)
    actual = server.server_address[1]
    auth = f"（需 Bearer {args.token[:3]}***）" if args.token else "（无鉴权）"
    print(f"[mock-cps] 监听 http://127.0.0.1:{actual} {auth}")
    print("[mock-cps] Ctrl+C 退出")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mock-cps] 已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
