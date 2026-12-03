"""CPS 虚拟设备仿真模块。

模拟 KTV 包间内的物理设备状态，让 Agent 的工具调用和"物理世界"产生闭环：

    Agent 决策 → send_command → 虚拟设备状态变化 → Agent 感知新状态 → 下一轮调度

所有状态用 SQLite 持久化，重启不丢。
第一版只做软件仿真，不宣称真实硬件感知。
"""

from __future__ import annotations

import json
import random
import threading
import time
from datetime import datetime
from typing import Any

from database.db import get_conn
from database.models import now_iso

# ---------------------------------------------------------------- 设备类型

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


def _now() -> str:
    return now_iso()


def ensure_schema() -> None:
    """幂等建表。"""
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS device_states (
                device_id    TEXT PRIMARY KEY,
                room_id      INTEGER NOT NULL,
                device_type  TEXT NOT NULL,
                state        TEXT NOT NULL,
                message      TEXT,
                updated_at   TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS device_events (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id      INTEGER NOT NULL,
                device_id    TEXT NOT NULL,
                command      TEXT NOT NULL,
                before       TEXT,
                after        TEXT,
                at           TEXT NOT NULL
            )"""
        )


def _defaults(room_id: int) -> dict[str, tuple[str, str | None]]:
    """默认设备状态。"""
    return {
        f"mic_{room_id}": ("microphone", "idle", None),
        f"speaker_{room_id}": ("speaker", "online", None),
        f"display_{room_id}": ("display", "standby", None),
        f"controller_{room_id}": ("room_controller", "normal", None),
    }


def init_room_devices(room_id: int) -> None:
    """给房间初始化 4 个设备，已存在则跳过。"""
    ensure_schema()
    with get_conn() as conn:
        for dev_id, (dev_type, state, msg) in _defaults(room_id).items():
            exists = conn.execute(
                "SELECT 1 FROM device_states WHERE device_id = ?", (dev_id,)
            ).fetchone()
            if not exists:
                conn.execute(
                    """INSERT INTO device_states
                           (device_id, room_id, device_type, state, message, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (dev_id, room_id, dev_type, state, msg, _now()),
                )


def read_all(room_id: int) -> list[dict[str, Any]]:
    """读取房间所有设备状态。"""
    init_room_devices(room_id)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM device_states WHERE room_id = ? ORDER BY device_id", (room_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def read_device(room_id: int, device_id: str) -> dict[str, Any] | None:
    init_room_devices(room_id)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM device_states WHERE room_id = ? AND device_id = ?",
            (room_id, device_id),
        ).fetchone()
    return dict(row) if row else None


def _write_event(room_id: int, device_id: str, command: str, before: str | None, after: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO device_events (room_id, device_id, command, before, after, at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (room_id, device_id, command, before, after, _now()),
        )


def send_command(room_id: int, device_id: str, command: str) -> dict[str, Any]:
    """向虚拟设备发送控制指令。

    这是"控制"环节——Agent 发出的动作在虚拟世界里产生实际状态变化。
    """
    init_room_devices(room_id)

    valid_commands = {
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

    if command not in valid_commands:
        return {
            "ok": False,
            "device_id": device_id,
            "command": command,
            "message": f"未知指令：{command}。支持：{sorted(valid_commands.keys())}",
        }

    device_type, expected_state = valid_commands[command]

    # 指令里可以只给 device_id，也可以给 room_id（自动选对应类型的第一个设备）
    if device_id not in valid_commands[f"{command}"]:
        pass

    # 找到目标设备
    with get_conn() as conn:
        target = None
        if device_id:
            row = conn.execute(
                "SELECT * FROM device_states WHERE device_id = ? AND room_id = ?",
                (device_id, room_id),
            ).fetchone()
            if row and row["device_type"] == device_type:
                target = dict(row)
        if target is None:
            row = conn.execute(
                "SELECT * FROM device_states WHERE room_id = ? AND device_type = ? LIMIT 1",
                (room_id, device_type),
            ).fetchone()
            if row:
                target = dict(row)

    if target is None:
        return {
            "ok": False,
            "message": f"房间 {room_id} 里没有 {device_type} 设备。",
        }

    before = target["state"]
    if before == expected_state:
        return {
            "ok": True,
            "device_id": target["device_id"],
            "before": before,
            "after": expected_state,
            "message": f"{target['device_id']} 已经是 {expected_state}，无需重复下发。",
        }

    with get_conn() as conn:
        # 模拟 10-50ms 延迟（传感器响应时间）
        time.sleep(random.uniform(0.01, 0.05))
        conn.execute(
            """UPDATE device_states SET state = ?, updated_at = ? WHERE device_id = ?""",
            (expected_state, _now(), target["device_id"]),
        )
    _write_event(room_id, target["device_id"], command, before, expected_state)

    return {
        "ok": True,
        "device_id": target["device_id"],
        "before": before,
        "after": expected_state,
        "device_type": target["device_type"],
        "message": f"{DEVICE_LABELS.get(device_type, device_type)} 状态已更新：{before} → {expected_state}",
    }


# ---------------------------------------------------------------- 感知：Agent 能读到的"物理世界"视图


def perceive_room(room_id: int) -> dict[str, Any]:
    """返回 Agent / UI 可读的"房间物理状态快照"。

    这是"感知"环节——Agent 每次决策前可以先读一次当前物理状态，
    避免基于过期信息做决策。
    """
    devices = read_all(room_id)
    mic = next((d for d in devices if d["device_type"] == "microphone"), None)
    display = next((d for d in devices if d["device_type"] == "display"), None)

    return {
        "ok": True,
        "room_id": room_id,
        "timestamp": _now(),
        "is_singing": mic is not None and mic["state"] == "in_use",
        "is_playing": display is not None and display["state"] == "playing",
        "devices": devices,
    }


def list_events(room_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """返回最近的控制事件历史。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM device_events WHERE room_id = ? ORDER BY id DESC LIMIT ?",
            (room_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 绑定业务事件


def on_song_start(room_id: int) -> list[dict[str, Any]]:
    """开始演唱时联动：麦克风占用 + 显示屏播放。"""
    results = [
        send_command(room_id, f"mic_{room_id}", "mic_use"),
        send_command(room_id, f"display_{room_id}", "display_play"),
    ]
    return results


def on_song_finish(room_id: int) -> list[dict[str, Any]]:
    """演唱结束时联动：麦克风释放 + 显示屏回待命。"""
    results = [
        send_command(room_id, f"mic_{room_id}", "mic_idle"),
        send_command(room_id, f"display_{room_id}", "display_standby"),
    ]
    return results


# ---------------------------------------------------------------- 守护线程：偶尔让设备"自动告警"（演示用）


_alarm_thread: threading.Thread | None = None


def _alarm_loop() -> None:
    """每隔一段时间随机让某个房间控制器进入 warning 状态，
    这样 Agent 有机会主动"感知 → 响应"。
    """
    import random

    while True:
        time.sleep(90)  # 90 秒一次
        rooms_seen = set()
        with get_conn() as conn:
            rows = conn.execute("SELECT DISTINCT room_id FROM device_states").fetchall()
            for row in rows:
                rooms_seen.add(int(row["room_id"]))
        for room_id in rooms_seen:
            if random.random() < 0.3:
                send_command(room_id, f"controller_{room_id}", "controller_warn")


def start_alarm_daemon() -> None:
    global _alarm_thread
    if _alarm_thread is not None and _alarm_thread.is_alive():
        return
    _alarm_thread = threading.Thread(target=_alarm_loop, name="cps-alarm", daemon=True)
    _alarm_thread.start()
