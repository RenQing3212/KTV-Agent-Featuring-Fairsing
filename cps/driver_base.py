"""设备驱动抽象层。

把"物理世界"的访问抽象成一组统一接口，让上层（Agent / 业务 / UI）
不关心底下是软件仿真还是真实硬件。

换驱动的方式：只改环境变量 CPS_DRIVER（见 cps/driver_factory.py），
上层代码一行都不用动。

基类里放的是"通用逻辑"——只依赖下面的抽象方法，两种驱动自动复用：
- perceive_room：聚合设备快照，算出是否在唱/是否在播
- on_song_start / on_song_finish：开播/唱完时联动麦克风与显示屏
- start_alarm_daemon：默认不启动，仿真驱动覆写
"""

from __future__ import annotations

import abc
from typing import Any

from database.models import now_iso

# ---------------------------------------------------------------- 设备常量
# 这些常量所有驱动共享，保证"指令表"在仿真与真实硬件之间一致。

DEVICE_TYPES = ("microphone", "speaker", "display", "room_controller")

MICROPHONE_STATES = ("idle", "in_use", "muted")
SPEAKER_STATES = ("online", "offline", "muted")
DISPLAY_STATES = ("standby", "playing", "menu")
CONTROLLER_STATES = ("normal", "warning", "fault")

DEVICE_LABELS = {
    "microphone": "🎤 麦克风",
    "speaker": "🔊 音响",
    "display": "🖥️ 显示屏",
    "room_controller": "⚙️ 房间控制器",
}

# 指令 -> (设备类型, 期望状态)。仿真驱动与 HTTP 驱动共用同一张表。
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
    return now_iso()


class BaseDeviceDriver(abc.ABC):
    """设备驱动基类。子类实现五个抽象方法即可接入。"""

    name: str = "base"

    # ---- 子类必须实现 ----

    @abc.abstractmethod
    def init_room_devices(self, room_id: int) -> None:
        """确保房间的设备已在物理层/中控里注册。幂等。"""

    @abc.abstractmethod
    def read_all(self, room_id: int) -> list[dict[str, Any]]:
        """读取房间所有设备状态，返回 dict 列表。"""

    @abc.abstractmethod
    def read_device(self, room_id: int, device_id: str) -> dict[str, Any] | None:
        """读取单个设备。"""

    @abc.abstractmethod
    def send_command(self, room_id: int, device_id: str, command: str) -> dict[str, Any]:
        """下发一条控制指令，返回结果（含 before/after）。"""

    @abc.abstractmethod
    def list_events(self, room_id: int, limit: int = 20) -> list[dict[str, Any]]:
        """读取最近的控制事件历史。"""

    # ---- 子类可选覆写 ----

    def health_check(self) -> dict[str, Any]:
        """探测驱动是否可用。本地仿真默认可用。"""
        return {"ok": True, "driver": self.name, "message": "driver is local"}

    def start_alarm_daemon(self) -> None:
        """默认不启动守护线程；仿真驱动会覆写以演示设备主动告警。"""
        return None

    # ---- 通用逻辑（依赖上面的抽象方法）----

    def perceive_room(self, room_id: int) -> dict[str, Any]:
        """返回 Agent / UI 可读的房间物理状态快照。"""
        devices = self.read_all(room_id)
        mic = next((d for d in devices if d.get("device_type") == "microphone"), None)
        display = next((d for d in devices if d.get("device_type") == "display"), None)
        return {
            "ok": True,
            "room_id": room_id,
            "timestamp": _now(),
            "is_singing": mic is not None and mic.get("state") == "in_use",
            "is_playing": display is not None and display.get("state") == "playing",
            "devices": devices,
            "driver": self.name,
        }

    def on_song_start(self, room_id: int) -> list[dict[str, Any]]:
        """开始演唱时联动：麦克风占用 + 显示屏播放。"""
        return [
            self.send_command(room_id, f"mic_{room_id}", "mic_use"),
            self.send_command(room_id, f"display_{room_id}", "display_play"),
        ]

    def on_song_finish(self, room_id: int) -> list[dict[str, Any]]:
        """演唱结束时联动：麦克风释放 + 显示屏回待命。"""
        return [
            self.send_command(room_id, f"mic_{room_id}", "mic_idle"),
            self.send_command(room_id, f"display_{room_id}", "display_standby"),
        ]
