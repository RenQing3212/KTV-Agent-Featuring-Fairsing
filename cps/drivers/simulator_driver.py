"""仿真设备驱动（软件模拟）。

把原 cps/simulator.py 的 SQLite 仿真逻辑搬到这里，实现 BaseDeviceDriver 接口。
默认驱动——不配置 CPS_DRIVER 时走它，行为与重构前完全一致。
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any

from cps.driver_base import DEVICE_LABELS, VALID_COMMANDS, BaseDeviceDriver
from database.db import get_conn
from database.models import now_iso


def _now() -> str:
    return now_iso()


class SimulatorDriver(BaseDeviceDriver):
    name = "simulator"

    # ---------------------------------------------------------------- schema

    @staticmethod
    def _ensure_schema() -> None:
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

    @staticmethod
    def _defaults(room_id: int) -> dict[str, tuple[str, str, str | None]]:
        return {
            f"mic_{room_id}": ("microphone", "idle", None),
            f"speaker_{room_id}": ("speaker", "online", None),
            f"display_{room_id}": ("display", "standby", None),
            f"controller_{room_id}": ("room_controller", "normal", None),
        }

    # ---------------------------------------------------------------- abstracts

    def init_room_devices(self, room_id: int) -> None:
        self._ensure_schema()
        with get_conn() as conn:
            for dev_id, (dev_type, state, msg) in self._defaults(room_id).items():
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

    def read_all(self, room_id: int) -> list[dict[str, Any]]:
        self.init_room_devices(room_id)
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM device_states WHERE room_id = ? ORDER BY device_id", (room_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def read_device(self, room_id: int, device_id: str) -> dict[str, Any] | None:
        self.init_room_devices(room_id)
        with get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM device_states WHERE room_id = ? AND device_id = ?",
                (room_id, device_id),
            ).fetchone()
        return dict(row) if row else None

    def _write_event(self, room_id: int, device_id: str, command: str, before: str | None, after: str) -> None:
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO device_events (room_id, device_id, command, before, after, at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (room_id, device_id, command, before, after, _now()),
            )

    def send_command(self, room_id: int, device_id: str, command: str) -> dict[str, Any]:
        self.init_room_devices(room_id)

        if command not in VALID_COMMANDS:
            return {
                "ok": False,
                "device_id": device_id,
                "command": command,
                "message": f"未知指令：{command}。支持：{sorted(VALID_COMMANDS.keys())}",
            }

        device_type, expected_state = VALID_COMMANDS[command]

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
        self._write_event(room_id, target["device_id"], command, before, expected_state)

        return {
            "ok": True,
            "device_id": target["device_id"],
            "before": before,
            "after": expected_state,
            "device_type": target["device_type"],
            "message": f"{DEVICE_LABELS.get(device_type, device_type)} 状态已更新：{before} → {expected_state}",
        }

    def list_events(self, room_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM device_events WHERE room_id = ? ORDER BY id DESC LIMIT ?",
                (room_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- 守护线程

    _alarm_thread: threading.Thread | None = None

    def _alarm_loop(self) -> None:
        while True:
            time.sleep(90)
            rooms_seen: set[int] = set()
            with get_conn() as conn:
                rows = conn.execute("SELECT DISTINCT room_id FROM device_states").fetchall()
                for row in rows:
                    rooms_seen.add(int(row["room_id"]))
            for room_id in rooms_seen:
                if random.random() < 0.3:
                    self.send_command(room_id, f"controller_{room_id}", "controller_warn")

    def start_alarm_daemon(self) -> None:
        if self._alarm_thread is not None and self._alarm_thread.is_alive():
            return
        self._alarm_thread = threading.Thread(
            target=self._alarm_loop, name="cps-alarm", daemon=True
        )
        self._alarm_thread.start()
