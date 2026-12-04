"""HTTP 中控真实驱动样例。

把控制指令通过 HTTP 发给一个"中控服务"（Central Control System），并从它读取
设备状态。这是"接外设即用"的关键一层：只要你的真实硬件/中控系统提供
符合下面契约的 HTTP 接口，配置 CPS_DRIVER=http 就能直接接上，Agent 与
业务层无需任何改动。

## 中控 HTTP 契约（驱动默认按此调用，mock 服务 scripts/mock_cps_server.py 已实现）

    GET  {base_url}/health                       → {ok, ...}
    GET  {base_url}/devices?room_id=1            → {ok, devices:[{device_id,room_id,device_type,state,message,updated_at}]}
    GET  {base_url}/device?room_id=1&device_id=mic_1 → {ok, device:{...}}
    POST {base_url}/command   body {room_id,device_id,command} → {ok,device_id,before,after,message}
    GET  {base_url}/events?room_id=1&limit=20    → {ok, events:[...]}

可选鉴权：配置 CPS_HTTP_TOKEN 后，所有请求带 Authorization: Bearer <token>。

## 错误分型（不静默失败）

    network / timeout / auth(401,403) / client(4xx) / server(5xx) / bad_response

- 读操作（devices/device/events）失败时，若 CPS_HTTP_FALLBACK=true（默认），
  降级返回本地仿真数据，保证界面不瘫痪；可通过 health_check() 与 last_error 发现降级。
- 写操作（command）失败时**不降级**——避免"以为下发了真实设备，其实只改了本地"
  的假象，直接返回错误让上层提示用户。
"""

from __future__ import annotations

import time
from typing import Any

import requests

from cps.driver_base import VALID_COMMANDS, BaseDeviceDriver


class HttpDeviceDriver(BaseDeviceDriver):
    name = "http"

    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout: float = 3.0,
        retries: int = 2,
        fallback: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.fallback = bool(fallback)
        self._simulator: Any = None
        self.last_error: dict[str, Any] | None = None

    # ---------------------------------------------------------------- internal

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _sim(self) -> Any:
        if self._simulator is None:
            from cps.drivers.simulator_driver import SimulatorDriver

            self._simulator = SimulatorDriver()
        return self._simulator

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """发请求，返回 (是否成功, 解析后的 dict)。失败时 dict 含 error_type。"""
        url = f"{self.base_url}{path}"
        last: tuple[str, str] = ("network", "未知错误")
        for attempt in range(self.retries + 1):
            try:
                resp = requests.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=self._headers(),
                    timeout=self.timeout,
                )
            except requests.exceptions.Timeout:
                last = ("timeout", f"请求中控超时（>{self.timeout}s）：{url}")
            except requests.exceptions.ConnectionError:
                last = ("network", f"无法连接到中控：{self.base_url}")
            except requests.exceptions.RequestException as exc:  # pragma: no cover - 兜底
                last = ("network", f"请求异常：{exc}")
            else:
                status = resp.status_code
                if status in (401, 403):
                    self.last_error = {
                        "ok": False, "error_type": "auth",
                        "message": f"中控鉴权失败（HTTP {status}）", "degraded": True,
                    }
                    return False, self.last_error
                if 400 <= status < 500:
                    msg = f"中控拒绝请求（HTTP {status}）"
                    try:
                        msg = resp.json().get("message") or msg
                    except Exception:
                        pass
                    self.last_error = {"ok": False, "error_type": "client", "message": msg, "degraded": True}
                    return False, self.last_error
                if 500 <= status < 600:
                    last = ("server", f"中控服务异常（HTTP {status}）")
                    # 5xx 可重试，落到下面的 backoff
                else:
                    try:
                        return True, resp.json()
                    except Exception:
                        self.last_error = {
                            "ok": False, "error_type": "bad_response",
                            "message": "中控返回了非 JSON 响应", "degraded": True,
                        }
                        return False, self.last_error
            if attempt < self.retries:
                time.sleep(0.2 * (attempt + 1))
        etype, msg = last
        self.last_error = {"ok": False, "error_type": etype, "message": msg, "degraded": True}
        return False, self.last_error

    # ---------------------------------------------------------------- abstracts

    def health_check(self) -> dict[str, Any]:
        ok, payload = self._request("GET", "/health")
        base = {"driver": self.name, "base_url": self.base_url}
        if ok:
            return {"ok": True, **base, "response": payload}
        return {**base, **payload}

    def init_room_devices(self, room_id: int) -> None:
        # 真实中控自行管理设备；这里只做一次轻量探测，绝不抛异常
        try:
            self._request("GET", "/devices", params={"room_id": room_id})
        except Exception:
            pass

    def read_all(self, room_id: int) -> list[dict[str, Any]]:
        ok, payload = self._request("GET", "/devices", params={"room_id": room_id})
        if ok and isinstance(payload, dict) and isinstance(payload.get("devices"), list):
            return payload["devices"]
        if self.fallback:
            return self._sim().read_all(room_id)
        return []

    def read_device(self, room_id: int, device_id: str) -> dict[str, Any] | None:
        ok, payload = self._request(
            "GET", "/device", params={"room_id": room_id, "device_id": device_id}
        )
        if ok and isinstance(payload, dict):
            dev = payload.get("device")
            if isinstance(dev, dict):
                return dev
        if self.fallback:
            return self._sim().read_device(room_id, device_id)
        return None

    def send_command(self, room_id: int, device_id: str, command: str) -> dict[str, Any]:
        if command not in VALID_COMMANDS:
            return {
                "ok": False,
                "device_id": device_id,
                "command": command,
                "message": f"未知指令：{command}。支持：{sorted(VALID_COMMANDS.keys())}",
            }
        ok, payload = self._request(
            "POST",
            "/command",
            json={"room_id": room_id, "device_id": device_id, "command": command},
        )
        if ok and isinstance(payload, dict):
            payload.setdefault("ok", True)
            return payload
        # 写失败不降级：避免"假装控制了真实设备"。如实返回错误。
        err = dict(payload)
        err.setdefault("ok", False)
        err["command"] = command
        err["device_id"] = device_id
        err["message"] = f"{err.get('message', '中控指令下发失败')}（未写入真实设备）"
        return err

    def list_events(self, room_id: int, limit: int = 20) -> list[dict[str, Any]]:
        ok, payload = self._request(
            "GET", "/events", params={"room_id": room_id, "limit": limit}
        )
        if ok and isinstance(payload, dict) and isinstance(payload.get("events"), list):
            return payload["events"]
        if self.fallback:
            return self._sim().list_events(room_id, limit)
        return []
