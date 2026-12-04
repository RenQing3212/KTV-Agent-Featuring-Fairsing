"""点歌队列管理工具：加歌、删歌、查队列、开唱。"""

from __future__ import annotations

from typing import Any

from database.models import (
    add_queue_item,
    delete_queue_item,
    ensure_user,
    find_queue_items_by_title,
    find_song_by_title,
    get_queue_item,
    get_user_name,
    list_queue,
    log_event,
    start_singing,
)


def format_queue(room_id: int) -> dict[str, Any]:
    """把队列转成大模型容易读的结构。"""
    items = list_queue(room_id)
    return {
        "room_id": room_id,
        "count": len(items),
        "items": [
            {
                "queue_id": it["queue_id"],
                "title": it["title"],
                "artist": it["artist"],
                "user_name": it["user_name"],
                "status": it["status"],
                "language": it["language"],
                "duration": it["duration"],
            }
            for it in items
        ],
    }


def add_song_to_queue(room_id: int, song_title: str, user_name: str) -> dict[str, Any]:
    """把一首歌加入指定用户的点歌队列。

    Args:
        room_id: 房间号
        song_title: 歌名，可以是模糊的，例如 "晴"
        user_name: 点歌人昵称，用户不存在会自动加入房间
    """
    title = (song_title or "").strip().strip("《》\"' ")
    if not title:
        return {"ok": False, "message": "歌名不能为空"}

    song = find_song_by_title(title)
    if not song:
        return {"ok": False, "message": f"曲库里没有找到《{title}》，可以先用搜索工具查一下歌名。"}

    user_id = ensure_user(room_id, user_name)
    queue_id = add_queue_item(room_id, int(song["id"]), user_id)
    log_event(room_id, "song_added", user_name, f"《{song['title']}》- {song['artist']}")
    return {
        "ok": True,
        "queue_id": queue_id,
        "title": song["title"],
        "artist": song["artist"],
        "user_name": user_name,
        "position": len(list_queue(room_id)),
        "message": f"已为{user_name}点播《{song['title']}》（{song['artist']}）。",
    }


def add_songs_to_queue(room_id: int, song_titles: list[str], user_name: str) -> dict[str, Any]:
    """一次加入多首歌，减少来回调用次数。

    Args:
        room_id: 房间号
        song_titles: 歌名列表，例如 ["晴天", "稻香"]
        user_name: 点歌人昵称
    """
    if isinstance(song_titles, str):
        song_titles = [song_titles]
    results = [add_song_to_queue(room_id, title, user_name) for title in song_titles]
    success = [r for r in results if r.get("ok")]
    failed = [r for r in results if not r.get("ok")]
    added_desc = "、".join(f"《{r['title']}》" for r in success)
    return {
        "ok": bool(success),
        "added": [{"queue_id": r["queue_id"], "title": r["title"]} for r in success],
        "failed": [r["message"] for r in failed],
        "message": (
            f"已为{user_name}加入 {len(success)} 首：{added_desc}。"
            if success
            else "一首都没加上。"
        )
        + (f"（{len(failed)} 首失败）" if failed else ""),
    }


def remove_song_from_queue(
    room_id: int,
    song_title: str = "",
    queue_id: int | None = None,
    user_name: str = "",
    actor: str = "",
    detail: str = "",
) -> dict[str, Any]:
    """从队列中删除歌曲。优先按 queue_id 精确删除，否则按歌名（可限定点歌人）。

    Args:
        room_id: 房间号
        song_title: 歌名，可以是模糊的
        queue_id: 队列项编号（从 get_queue 工具返回里拿）
        user_name: 只删这个人点的歌
        actor: 操作者昵称（用于房间动态），为空时取歌曲所有者
        detail: 动态展示文案，为空时自动生成
    """
    if queue_id is not None:
        item = get_queue_item(int(queue_id))
        if not item:
            return {"ok": False, "message": f"队列里没有编号为 {queue_id} 的歌。"}
        delete_queue_item(int(queue_id))
        owner = get_user_name(int(item["user_id"]))
        log_event(room_id, "song_removed", actor or owner, detail or f"队列项 {queue_id}")
        return {"ok": True, "removed": queue_id, "message": f"已删除队列项 {queue_id}。"}

    title = (song_title or "").strip().strip("《》\"' ")
    if not title:
        return {"ok": False, "message": "请提供要删除的歌名或队列编号。"}

    matches = find_queue_items_by_title(room_id, title)
    if user_name:
        matches = [m for m in matches if m["user_name"] == user_name]
    if not matches:
        return {"ok": False, "message": f"队列里没有《{title}》。"}

    target = matches[0]
    delete_queue_item(int(target["id"]))
    log_event(
        room_id, "song_removed", actor or target["user_name"],
        detail or f"《{target['title']}》",
    )
    return {
        "ok": True,
        "removed": target["id"],
        "title": target["title"],
        "user_name": target["user_name"],
        "message": f"已从队列删除{target['user_name']}的《{target['title']}》。",
    }


def get_queue(room_id: int) -> dict[str, Any]:
    """查看当前点歌队列。

    Args:
        room_id: 房间号
    """
    data = format_queue(room_id)
    if data["count"] == 0:
        data["message"] = "当前队列是空的。"
    else:
        data["message"] = f"当前队列共 {data['count']} 首歌。"
    return data


def start_song(room_id: int, queue_id: int) -> dict[str, Any]:
    """把某首歌标记为"正在演唱"。

    Args:
        room_id: 房间号
        queue_id: 队列项编号
    """
    ok = start_singing(int(queue_id))
    if not ok:
        return {"ok": False, "message": "这首歌不在待唱状态，无法开唱。"}
    item = get_queue_item(int(queue_id))
    return {"ok": True, "queue_id": queue_id, "song_id": item["song_id"] if item else None}
