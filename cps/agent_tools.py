"""CPS 仿真层：虚拟设备与物理-信息闭环。"""

import json
from typing import Any

from cps.simulator import (
    DEVICE_LABELS,
    on_song_finish,
    on_song_start,
    perceive_room,
    read_all,
    send_command,
    start_alarm_daemon,
)
from database.models import ensure_user, find_song_by_title, list_queue, list_users


# ---------------------------------------------------------------- Agent 工具


def cps_get_device_status(room_id: int) -> str:
    """查询虚拟设备状态，返回麦克风、音响、显示屏、控制器的当前状态。

    Args:
        room_id: 房间号
    """
    snapshot = perceive_room(room_id)
    return json.dumps(snapshot, ensure_ascii=False)


def cps_send_command(room_id: int, command: str) -> str:
    """向虚拟设备发送控制指令。可用指令：

    mic_idle / mic_use / mic_mute | speaker_on / speaker_off / speaker_mute
    display_play / display_standby / display_menu | controller_reset / controller_warn

    Args:
        room_id: 房间号
        command: 指令名（见上）
    """
    return json.dumps(send_command(room_id, "", command), ensure_ascii=False)


def create_room(name: str = "新包厢") -> str:
    """创建一个 KTV 房间。

    Args:
        name: 房间名，例如 "生日局包厢"
    """
    from database.models import ensure_room

    rid = ensure_room(name)
    return json.dumps({"ok": True, "room_id": rid, "message": f"已创建房间 {rid}：{name}"}, ensure_ascii=False)


def join_room(room_id: int, user_name: str) -> str:
    """加入一个已存在的房间，或创建并加入。

    Args:
        room_id: 房间号
        user_name: 用户昵称
    """
    ensure_user(room_id, user_name)
    return json.dumps({"ok": True, "room_id": room_id, "user": user_name, "message": f"{user_name} 已进入房间 {room_id}"}, ensure_ascii=False)


def resolve_user(room_id: int, nickname: str) -> str:
    """把用户说出的昵称解析成系统唯一身份。遇重名时返回歧义让上层追问。

    Args:
        room_id: 房间号
        nickname: 昵称，例如 "张三" 或 "老张"
    """
    nickname = nickname.strip()
    users = list_users(room_id)
    matches = []
    for u in users:
        if nickname == u["name"] or nickname in u["name"]:
            matches.append(u)
    if not matches:
        return json.dumps({"ok": False, "message": f"房间 {room_id} 里没有叫「{nickname}」的成员。当前成员：" + "、".join(u["name"] for u in users)}, ensure_ascii=False)
    if len(matches) > 1:
        return json.dumps(
            {"ok": False, "ambiguous": [u["name"] for u in matches],
             "message": f"「{nickname}」匹配到多个人：{'、'.join(u['name'])}，请明确说全名。"},
            ensure_ascii=False,
        )
    return json.dumps(
        {"ok": True, "user_id": int(matches[0]["id"]), "name": matches[0]["name"]},
        ensure_ascii=False,
    )
