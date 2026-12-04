"""FairSing 公平轮麦调度（本项目的独立创新功能）。

公平规则（按优先级依次比较）：
    规则 1：演唱总次数最少的人优先。
    规则 2：次数相同，等待时间最长的人优先。
    规则 3：仍然相同，本轮还没唱过的人优先。
    规则 4：已离开房间、或没有待唱歌曲的人，跳过不参与调度。

另外增加一条工程规则（防止同一人被连续安排两次）：
    规则 0：已经被安排但还没开唱的人，本轮不再重复安排。

排序结果是一个稳定的全序（最后用 user_id 兜底），所以相同输入永远得到相同输出，
这一点让调度算法可以被单元测试覆盖。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database.models import (
    add_singing_record,
    clear_scheduled_user,
    count_sings,
    finish_queue_item,
    get_schedule_state,
    list_queue,
    list_records,
    list_users,
    log_event,
    now_iso,
    pending_count,
    save_schedule_state,
)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def build_singer_stats(room_id: int) -> list[dict[str, Any]]:
    """汇总每位歌手的调度依据数据。"""
    users = list_users(room_id)
    state = get_schedule_state(room_id)
    round_no = int(state["round_no"] or 0)
    scheduled_id = state["scheduled_user_id"]
    now = datetime.now()

    stats: list[dict[str, Any]] = []
    for user in users:
        user_id = int(user["id"])
        records = list_records(room_id, user_id)
        total = len(records)
        last_sung_at = records[0]["sung_at"] if records else None

        # 等待时间的锚点：唱过就用最后一次演唱时间，没唱过就用进房时间
        anchor = last_sung_at or user["joined_at"]
        anchor_dt = _parse_ts(anchor)
        wait_minutes = 0
        if anchor_dt:
            wait_minutes = max(0, int((now - anchor_dt).total_seconds() // 60))

        stats.append(
            {
                "user_id": user_id,
                "name": user["name"],
                "status": user["status"],
                "total_sings": total,
                "wait_minutes": wait_minutes,
                "last_sung_at": last_sung_at,
                "pending_songs": pending_count(room_id, user_id),
                "sung_in_current_round": count_sings(room_id, user_id, round_no) > 0,
                "is_scheduled": scheduled_id == user_id,
                "_anchor": anchor,
            }
        )
    return stats


def _sort_key(item: dict[str, Any]) -> tuple:
    return (
        1 if item["is_scheduled"] else 0,          # 规则 0：已安排的排后面
        item["total_sings"],                        # 规则 1：次数少优先
        item["_anchor"],                            # 规则 2：锚点越早 = 等得越久，优先
        1 if item["sung_in_current_round"] else 0,  # 规则 3：本轮没唱的优先
        item["user_id"],                            # 兜底：保证排序稳定
    )


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def _explain(candidate: dict[str, Any], candidates: list[dict[str, Any]]) -> str:
    """生成"为什么是他"的人话解释，方便在界面和答辩时展示。"""
    parts: list[str] = []
    min_total = min(c["total_sings"] for c in candidates)
    if candidate["total_sings"] == min_total:
        parts.append(f"演唱次数最少（{candidate['total_sings']} 首）")

    same_level = [c for c in candidates if c["total_sings"] == candidate["total_sings"]]
    max_wait = max(c["wait_minutes"] for c in same_level)
    if candidate["wait_minutes"] == max_wait and len(same_level) > 1:
        parts.append(f"同次数里等待最久（{candidate['wait_minutes']} 分钟）")

    if not candidate["sung_in_current_round"]:
        parts.append("本轮还没有演唱")

    return "，".join(parts) if parts else "按稳定顺序排到队首"


def rank_fair_order(room_id: int) -> dict[str, Any]:
    """返回完整的公平演唱顺序（只计算，不修改状态）。"""
    stats = build_singer_stats(room_id)
    state = get_schedule_state(room_id)

    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for item in stats:
        if item["status"] != "active":
            skipped.append(
                {"name": item["name"], "reason": "已离开房间", "user_id": str(item["user_id"])}
            )
        elif item["pending_songs"] <= 0:
            skipped.append(
                {"name": item["name"], "reason": "没有待唱歌曲", "user_id": str(item["user_id"])}
            )
        else:
            candidates.append(item)

    candidates.sort(key=_sort_key)
    for index, item in enumerate(candidates, start=1):
        item["rank"] = index
        item["reason"] = _explain(item, candidates)

    return {
        "room_id": room_id,
        "round_no": int(state["round_no"] or 0),
        "candidates": [_public(c) for c in candidates],
        "skipped": skipped,
        "message": (
            f"共 {len(candidates)} 位可安排歌手。"
            if candidates
            else "当前没有可安排的歌手（可能都没有待唱歌曲）。"
        ),
    }


def schedule_next_singer(room_id: int, apply: bool = True) -> dict[str, Any]:
    """按 FairSing 规则选出下一位演唱者。

    Args:
        room_id: 房间号
        apply: 是否把"已安排"状态写回调度表（默认 True，防止重复安排同一人）
    """
    ranked = rank_fair_order(room_id)
    if not ranked["candidates"]:
        return {
            "ok": False,
            "next_singer": None,
            "order": [],
            "skipped": ranked["skipped"],
            "message": "暂时安排不了下一位：没有可用的待唱歌曲。",
        }

    top = ranked["candidates"][0]
    if apply:
        save_schedule_state(room_id, scheduled_user_id=top["user_id"], scheduled_at=now_iso())
        log_event(room_id, "scheduled", top["name"], top.get("reason", "") or f"排到第 {top['rank']} 位")

    return {
        "ok": True,
        "next_singer": top,
        "order": ranked["candidates"],
        "skipped": ranked["skipped"],
        "round_no": ranked["round_no"],
        "message": (
            f"下一位是 {top['name']}：已唱 {top['total_sings']} 首，"
            f"等待 {top['wait_minutes']} 分钟。"
        ),
    }


def get_singing_stats(room_id: int) -> dict[str, Any]:
    """查看每位歌手的演唱次数、等待时间和待唱歌曲数。

    Args:
        room_id: 房间号
    """
    stats = [_public(item) for item in build_singer_stats(room_id)]
    stats.sort(key=lambda s: (-s["total_sings"], s["wait_minutes"]))
    if not stats:
        return {"ok": False, "singers": [], "message": "房间里还没有歌手。"}
    return {
        "ok": True,
        "singers": stats,
        "message": f"共有 {len(stats)} 位歌手。",
    }


def _maybe_advance_round(room_id: int, round_no: int) -> int:
    """判断是否进入下一轮。

    推进条件：本轮已经有人唱过，并且所有"还有歌等着唱"的人都已经唱过。
    没有待唱歌曲的人不阻塞轮次推进（对应规则 4：跳过）。
    """
    active_users = list_users(room_id, only_active=True)
    if not active_users:
        return round_no

    sung_this_round = [
        int(u["id"]) for u in active_users if count_sings(room_id, int(u["id"]), round_no) > 0
    ]
    if not sung_this_round:
        return round_no

    waiting = [
        int(u["id"])
        for u in active_users
        if int(u["id"]) not in sung_this_round and pending_count(room_id, int(u["id"])) > 0
    ]
    if waiting:
        return round_no
    return round_no + 1


def mark_song_sung(room_id: int, queue_id: int | None = None, song_title: str = "") -> dict[str, Any]:
    """确认一首歌唱完：写入演唱记录、更新轮次，并返回更新后的调度建议。

    Args:
        room_id: 房间号
        queue_id: 队列项编号，优先使用
        song_title: 歌名，未给 queue_id 时按歌名匹配
    """
    items = list_queue(room_id)
    if not items:
        return {"ok": False, "message": "队列是空的，没有可标记的歌曲。"}

    target = None
    if queue_id is not None:
        target = next((i for i in items if i["queue_id"] == int(queue_id)), None)
    elif song_title.strip():
        key = song_title.strip().strip("《》")
        target = next((i for i in items if i["title"] == key), None)
        if not target:
            target = next((i for i in items if key in i["title"]), None)
    else:
        target = next((i for i in items if i["status"] == "singing"), items[0])

    if not target:
        return {"ok": False, "message": "队列里没有找到这首歌。"}

    state = get_schedule_state(room_id)
    round_no = int(state["round_no"] or 0)

    if not finish_queue_item(int(target["queue_id"])):
        return {"ok": False, "message": "这首歌已经唱过了。"}

    add_singing_record(
        room_id, int(target["user_id"]), int(target["song_id"]), int(target["queue_id"]), round_no
    )
    save_schedule_state(room_id, last_singer_id=int(target["user_id"]))
    clear_scheduled_user(room_id)

    new_round = _maybe_advance_round(room_id, round_no)
    if new_round != round_no:
        save_schedule_state(room_id, round_no=new_round)

    log_event(
        room_id, "song_finished", target["user_name"],
        f"《{target['title']}》" + (f"（进入第 {new_round + 1} 轮）" if new_round != round_no else ""),
    )

    return {
        "ok": True,
        "title": target["title"],
        "user_name": target["user_name"],
        "round_no": new_round,
        "round_advanced": new_round != round_no,
        "message": f"{target['user_name']} 的《{target['title']}》已记为唱完"
        + (f"，进入第 {new_round + 1} 轮。" if new_round != round_no else "。"),
    }
