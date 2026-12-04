"""CPS 公共 API。

所有上层（app.py / agent / tools）统一从这里导入，底下是仿真还是真实 HTTP
中控由 CPS_DRIVER 环境变量决定，调用方无感知。
"""

from __future__ import annotations

from typing import Any

from cps.driver_base import (
    CONTROLLER_STATES,
    DEVICE_LABELS,
    DEVICE_TYPES,
    DISPLAY_STATES,
    MICROPHONE_STATES,
    SPEAKER_STATES,
    VALID_COMMANDS,
)
from cps.driver_factory import get_active_driver


def get_driver() -> Any:
    return get_active_driver()


def init_room_devices(room_id: int) -> None:
    get_active_driver().init_room_devices(room_id)


def read_all(room_id: int) -> list[dict[str, Any]]:
    return get_active_driver().read_all(room_id)


def read_device(room_id: int, device_id: str) -> dict[str, Any] | None:
    return get_active_driver().read_device(room_id, device_id)


def send_command(room_id: int, device_id: str, command: str) -> dict[str, Any]:
    return get_active_driver().send_command(room_id, device_id, command)


def list_events(room_id: int, limit: int = 20) -> list[dict[str, Any]]:
    return get_active_driver().list_events(room_id, limit)


def perceive_room(room_id: int) -> dict[str, Any]:
    return get_active_driver().perceive_room(room_id)


def on_song_start(room_id: int) -> list[dict[str, Any]]:
    return get_active_driver().on_song_start(room_id)


def on_song_finish(room_id: int) -> list[dict[str, Any]]:
    return get_active_driver().on_song_finish(room_id)


def start_alarm_daemon() -> None:
    get_active_driver().start_alarm_daemon()


def health_check() -> dict[str, Any]:
    return get_active_driver().health_check()


__all__ = [
    "get_driver",
    "init_room_devices",
    "read_all",
    "read_device",
    "send_command",
    "list_events",
    "perceive_room",
    "on_song_start",
    "on_song_finish",
    "start_alarm_daemon",
    "health_check",
    "DEVICE_LABELS",
    "DEVICE_TYPES",
    "MICROPHONE_STATES",
    "SPEAKER_STATES",
    "DISPLAY_STATES",
    "CONTROLLER_STATES",
    "VALID_COMMANDS",
]
