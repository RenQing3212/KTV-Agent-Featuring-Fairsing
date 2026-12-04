"""真实播放控制。

把一首歌从曲库/队列推到"演唱中"状态，并联动 CPS 设备（显示屏播放、麦克风占用）。
所有客户端通过共享库 + 前端定时刷新，看到同一首歌在播。
"""

from __future__ import annotations

from typing import Any

from cps.simulator import on_song_start
from database.models import (
    add_queue_item,
    ensure_user,
    get_queue_item,
    get_song,
    get_user_name,
    list_queue,
    log_event,
    query_songs,
    start_singing,
)


def play_song(
    room_id: int,
    song_title: str = "",
    artist: str = "",
    queue_id: int | None = None,
    user_name: str = "",
) -> dict[str, Any]:
    """真实播放一首歌。

    优先按 queue_id 播放队列里已有的歌；否则按歌名（可加歌手）在曲库里找，
    找不到合适的队列项就为 user_name 现点一首再播。播放会：
    - 把该队列项标记为 singing（同房间同时只一首）
    - 触发 CPS：显示屏→playing、麦克风→in_use
    - 写入"开始演唱"房间动态

    Returns:
        带 ok / title / artist / preview_url / artwork_url / queue_id / message 的字典。
    """
    room_id = int(room_id)
    qid = int(queue_id) if queue_id else None

    song: dict[str, Any] | None = None
    queue_id_final: int | None = None
    actor = (user_name or "").strip()

    if qid:
        item = get_queue_item(qid)
        if not item or int(item["room_id"]) != room_id:
            return {"ok": False, "message": f"队列里没有编号为 {qid} 的歌。"}
        song = get_song(int(item["song_id"]))
        queue_id_final = qid
        if not actor:
            actor = get_user_name(int(item["user_id"]))
    else:
        title = (song_title or "").strip().strip("《》\"' ")
        if not title:
            return {"ok": False, "message": "请告诉我要播放哪首歌（歌名或队列编号）。"}
        found = query_songs(keyword=title, artist=(artist or "").strip(), limit=1)
        if not found:
            return {
                "ok": False,
                "message": f"曲库里没找到《{title}》，可以先让我「搜索歌曲」看看有什么。",
            }
        song = found[0]
        # 队列里已有同名待唱项就直接播它，否则点一首再播
        existing = [
            q for q in list_queue(room_id)
            if q["status"] == "pending" and q["title"] == song["title"]
        ]
        if existing:
            queue_id_final = int(existing[0]["queue_id"])
            if not actor:
                actor = existing[0]["user_name"]
        else:
            uid = ensure_user(room_id, actor or "未知用户")
            queue_id_final = add_queue_item(room_id, int(song["id"]), uid)
            log_event(room_id, "song_added", actor or "未知用户",
                      f"《{song['title']}》- {song['artist']}")

    if song is None or queue_id_final is None:
        return {"ok": False, "message": "找不到可播放的歌曲。"}

    # 标记演唱中（同一房间同时只保留一首 singing）
    if not start_singing(queue_id_final):
        return {"ok": False, "message": "这首歌当前状态无法播放，可能已经在唱了。"}

    # 触发 CPS 设备联动：显示屏播放、麦克风占用
    for _ in on_song_start(room_id):
        pass

    log_event(room_id, "song_started", actor, f"《{song['title']}》")

    return {
        "ok": True,
        "title": song["title"],
        "artist": song["artist"],
        "preview_url": song.get("preview_url", ""),
        "artwork_url": song.get("artwork_url", ""),
        "queue_id": queue_id_final,
        "message": f"正在为你播放《{song['title']}》- {song['artist']}。",
    }
