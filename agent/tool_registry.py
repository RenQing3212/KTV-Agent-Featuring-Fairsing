"""把业务工具包装成 smolagents 可识别的 Tool。

这一层是"适配层"，只做三件事：
1. 把参数整理成业务函数需要的形状；
2. 调用 tools/ 里的纯 Python 逻辑；
3. 把结果序列化成 JSON 字符串返回给大模型。

注意：这里没有任何业务规则，业务规则全在 tools/ 里。
所以换掉 smolagents 也不会影响业务代码。
"""

from __future__ import annotations

import json
import re
from typing import Any

from smolagents import tool

from cps.agent_tools import (
    cps_get_device_status,
    cps_send_command,
    create_room,
    join_room,
    resolve_user,
)
from database.models import list_users
from tools import fair_scheduler, player, queue_manager, song_recommend, song_search


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


@tool
def list_singers(room_id: int) -> str:
    """查看房间里所有歌手以及各自的演唱情况。

    Args:
        room_id: 房间号
    """
    users = list_users(room_id)
    return _dumps(
        {
            "ok": bool(users),
            "singers": [
                {"name": u["name"], "status": u["status"], "joined_at": u["joined_at"]}
                for u in users
            ],
            "message": f"房间里有 {len(users)} 位歌手。",
        }
    )


@tool
def search_songs(
    keyword: str = "",
    artist: str = "",
    language: str = "",
    genre: str = "",
    tag: str = "",
    difficulty_max: int = 5,
    limit: int = 10,
) -> str:
    """按条件搜索曲库里的歌曲，只查不点。

    Args:
        keyword: 歌名关键词，可为空
        artist: 歌手名，可为空
        language: 语种，中文 / 粤语 / 英文，可为空
        genre: 风格，流行 / 摇滚 / 民谣 / 抒情 / 国风 / 对唱 / 舞曲，可为空
        tag: 标签，例如 经典 / 伤感 / 大合唱 / 热场，可为空
        difficulty_max: 难度上限，1 最易 5 最难
        limit: 最多返回几首
    """
    return _dumps(
        song_search.search_songs(
            keyword=keyword,
            artist=artist,
            language=language,
            genre=genre,
            tag=tag,
            difficulty_max=difficulty_max,
            limit=limit,
        )
    )


@tool
def recommend_songs(
    scene: str = "",
    language: str = "",
    genre: str = "",
    limit: int = 5,
    room_id: int = 0,
) -> str:
    """按场景推荐歌曲，会自动排除该房间已经点过的歌。

    Args:
        scene: 场景，聚会 / 生日 / 热场 / 安静 / 怀旧 / 对唱 / 国风 / 励志 / 伤感
        language: 语种，中文 / 粤语，可为空
        genre: 风格，可为空
        limit: 推荐几首
        room_id: 房间号，传了才会去重
    """
    return _dumps(
        song_recommend.recommend_songs(
            scene=scene,
            language=language,
            genre=genre,
            limit=limit,
            room_id=room_id or None,
        )
    )


def _split_titles(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    parts = re.split(r"[、,，;；/\n]+", str(raw))
    return [p.strip().strip("《》\"' ") for p in parts if p.strip()]


@tool
def add_songs_to_queue(room_id: int, song_titles: str, user_name: str) -> str:
    """把一到多首歌加入某位歌手的点歌队列。

    Args:
        room_id: 房间号
        song_titles: 歌名，多首用顿号或逗号分隔，例如 "晴天、稻香"
        user_name: 点歌人昵称，不存在会自动加入房间
    """
    titles = _split_titles(song_titles)
    if not titles:
        return _dumps({"ok": False, "message": "没有识别到歌名。"})
    return _dumps(queue_manager.add_songs_to_queue(room_id, titles, user_name))


@tool
def remove_song_from_queue(
    room_id: int, song_title: str = "", queue_id: int = 0, user_name: str = ""
) -> str:
    """从点歌队列中删除歌曲。

    Args:
        room_id: 房间号
        song_title: 要删除的歌名，可为空
        queue_id: 队列项编号，传了会优先按编号删除，可为 0
        user_name: 只删除这个人点的歌，可为空
    """
    return _dumps(
        queue_manager.remove_song_from_queue(
            room_id,
            song_title=song_title,
            queue_id=int(queue_id) or None,
            user_name=user_name,
        )
    )


@tool
def get_queue(room_id: int) -> str:
    """查看当前点歌队列。

    Args:
        room_id: 房间号
    """
    return _dumps(queue_manager.get_queue(room_id))


@tool
def play_song(
    room_id: int,
    song_title: str = "",
    artist: str = "",
    queue_id: int = 0,
    user_name: str = "",
) -> str:
    """真实播放一首歌（会真的出声音）：把歌推到"演唱中"，并点亮显示屏/麦克风。

    用户说"放一首/播放/唱 X"、"切到 X"、"来一首周杰伦的歌"时调用。
    优先用 queue_id 播队列里的歌；否则按歌名（可加歌手）在曲库找，找不到队列项会自动点一首再播。

    Args:
        room_id: 房间号
        song_title: 歌名，可为空（与 queue_id 二选一）
        artist: 歌手名，可选，用于缩小范围
        queue_id: 队列项编号，传了优先按编号播放，可为 0
        user_name: 为谁播放，不传用默认点歌人；现点歌时记到这个人名下
    """
    return _dumps(
        player.play_song(
            room_id=room_id,
            song_title=song_title,
            artist=artist,
            queue_id=int(queue_id) or None,
            user_name=user_name,
        )
    )


@tool
def get_singing_stats(room_id: int) -> str:
    """查看每位歌手唱了几首、等了多久、还有几首待唱。

    Args:
        room_id: 房间号
    """
    return _dumps(fair_scheduler.get_singing_stats(room_id))


@tool
def schedule_next_singer(room_id: int) -> str:
    """按 FairSing 公平规则选出下一位演唱者（次数最少 → 等待最久 → 本轮没唱）。

    Args:
        room_id: 房间号
    """
    return _dumps(fair_scheduler.schedule_next_singer(room_id, apply=True))


@tool
def mark_song_sung(room_id: int, song_title: str = "", queue_id: int = 0) -> str:
    """把一首歌标记为"已唱完"，写入演唱记录并推进轮次。

    Args:
        room_id: 房间号
        song_title: 刚唱完的歌名，可为空
        queue_id: 队列项编号，传了优先用它，可为 0
    """
    return _dumps(
        fair_scheduler.mark_song_sung(
            room_id, queue_id=int(queue_id) or None, song_title=song_title
        )
    )


@tool
def create_room_tool(name: str = "新包厢") -> str:
    """创建一个 KTV 房间。

    Args:
        name: 房间名，例如 "生日局包厢"
    """
    return create_room(name=name)


@tool
def join_room_tool(room_id: int, user_name: str) -> str:
    """加入一个已存在的房间，或创建并加入。

    Args:
        room_id: 房间号
        user_name: 用户昵称
    """
    return join_room(room_id=room_id, user_name=user_name)


@tool
def resolve_user_tool(room_id: int, nickname: str) -> str:
    """把用户说出的昵称解析成系统唯一身份。遇重名时返回歧义让上层追问。

    Args:
        room_id: 房间号
        nickname: 昵称，例如 "张三" 或 "老张"
    """
    return resolve_user(room_id=room_id, nickname=nickname)


@tool
def get_device_status_tool(room_id: int) -> str:
    """查询虚拟设备状态，返回麦克风、音响、显示屏、控制器的当前状态。

    Args:
        room_id: 房间号
    """
    return cps_get_device_status(room_id=room_id)


@tool
def send_device_command_tool(room_id: int, command: str) -> str:
    """向虚拟设备发送控制指令。可用指令：

    mic_idle / mic_use / mic_mute | speaker_on / speaker_off / speaker_mute
    display_play / display_standby / display_menu | controller_reset / controller_warn

    Args:
        room_id: 房间号
        command: 指令名（见上）
    """
    return cps_send_command(room_id=room_id, command=command)


ALL_TOOLS = [
    list_singers,
    search_songs,
    recommend_songs,
    add_songs_to_queue,
    remove_song_from_queue,
    get_queue,
    play_song,
    get_singing_stats,
    schedule_next_singer,
    mark_song_sung,
    # CPS / 房间管理
    create_room_tool,
    join_room_tool,
    resolve_user_tool,
    get_device_status_tool,
    send_device_command_tool,
]
