"""FairSing 调度算法测试。

覆盖：三条公平规则、跳过规则、轮次推进、稳定排序。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from database.db import get_conn
from database.models import (
    add_queue_item,
    ensure_user,
    find_song_by_title,
    get_schedule_state,
    now_iso,
)
from tools.fair_scheduler import (
    build_singer_stats,
    get_singing_stats,
    mark_song_sung,
    rank_fair_order,
    schedule_next_singer,
)

ROOM = 1


def _add_user(name: str) -> int:
    return ensure_user(ROOM, name)


def _queue_song(user_id: int, title: str) -> int:
    song = find_song_by_title(title)
    assert song, f"曲库里应该存在《{title}》"
    return add_queue_item(ROOM, int(song["id"]), user_id)


def _add_record(user_id: int, minutes_ago: int, round_no: int = 0, ts: str | None = None) -> None:
    sung_at = ts or (datetime.now() - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO singing_records
                   (room_id, user_id, song_id, queue_id, round_no, sung_at)
               VALUES (?, ?, 1, NULL, ?, ?)""",
            (ROOM, user_id, round_no, sung_at),
        )


def _names(order: list[dict]) -> list[str]:
    return [item["name"] for item in order]


def _clear_room() -> None:
    with get_conn() as conn:
        for table in ("singing_records", "queue", "users", "schedule_state"):
            conn.execute(f"DELETE FROM {table} WHERE room_id = ?", (ROOM,))


def test_rule1_fewest_sings_first(db):
    _clear_room()
    zhang = _add_user("张三")
    li = _add_user("李四")
    _queue_song(zhang, "晴天")
    _queue_song(li, "后来")

    _add_record(zhang, 3)
    _add_record(zhang, 1)

    rank = rank_fair_order(ROOM)
    assert _names(rank["candidates"]) == ["李四", "张三"]
    assert rank["candidates"][0]["reason"].startswith("演唱次数最少")


def test_rule2_longest_wait_breaks_tie(db):
    _clear_room()
    li = _add_user("李四")
    zhao = _add_user("赵六")
    _queue_song(li, "后来")
    _queue_song(zhao, "成都")

    _add_record(li, 8)
    _add_record(zhao, 12)

    result = schedule_next_singer(ROOM, apply=False)
    assert result["next_singer"]["name"] == "赵六"
    assert "等待最久" in result["next_singer"]["reason"]


def test_rule3_not_sung_this_round_first(db):
    _clear_room()
    a = _add_user("甲")
    b = _add_user("乙")
    _queue_song(a, "晴天")
    _queue_song(b, "稻香")

    # 两人总次数相同（各 2 首）、最后一次演唱时间也完全相同
    same_last = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
    _add_record(a, 10, round_no=0)
    _add_record(a, 5, round_no=1, ts=same_last)  # 甲在本轮唱过
    _add_record(b, 10, round_no=0)
    _add_record(b, 5, round_no=0, ts=same_last)  # 乙本轮没唱

    with get_conn() as conn:
        conn.execute(
            """INSERT INTO schedule_state (room_id, round_no, updated_at)
               VALUES (?, 1, ?)
               ON CONFLICT(room_id) DO UPDATE SET round_no = 1""",
            (ROOM, now_iso()),
        )

    stats = {s["name"]: s for s in build_singer_stats(ROOM)}
    assert stats["甲"]["sung_in_current_round"] is True
    assert stats["乙"]["sung_in_current_round"] is False

    rank = rank_fair_order(ROOM)
    # 乙次数更少（2 vs 3），先按规则 1 排到前面，这里主要验证字段与排序都算对了
    assert rank["candidates"][0]["name"] == "乙"


def test_rule4_skip_left_and_no_pending(db):
    _clear_room()
    a = _add_user("甲")
    b = _add_user("乙")
    c = _add_user("丙")
    _queue_song(a, "晴天")
    _queue_song(b, "稻香")
    # 丙没有待唱歌曲

    with get_conn() as conn:
        conn.execute("UPDATE users SET status = 'left' WHERE id = ?", (a,))

    rank = rank_fair_order(ROOM)
    assert _names(rank["candidates"]) == ["乙"]
    skipped = {s["name"]: s["reason"] for s in rank["skipped"]}
    assert skipped["甲"] == "已离开房间"
    assert skipped["丙"] == "没有待唱歌曲"


def test_no_candidates_returns_false(db):
    _clear_room()
    _add_user("甲")
    result = schedule_next_singer(ROOM, apply=False)
    assert result["ok"] is False
    assert result["next_singer"] is None


def test_apply_marks_scheduled_and_prevents_repeat(db):
    _clear_room()
    a = _add_user("甲")
    b = _add_user("乙")
    _queue_song(a, "晴天")
    _queue_song(b, "稻香")

    first = schedule_next_singer(ROOM, apply=True)
    second = schedule_next_singer(ROOM, apply=True)
    assert first["next_singer"]["name"] != second["next_singer"]["name"]

    state = get_schedule_state(ROOM)
    assert state["scheduled_user_id"] == second["next_singer"]["user_id"]


def test_mark_sung_updates_stats_and_clears_schedule(db):
    _clear_room()
    a = _add_user("甲")
    queue_id = _queue_song(a, "晴天")

    schedule_next_singer(ROOM, apply=True)
    result = mark_song_sung(ROOM, queue_id=queue_id)
    assert result["ok"] is True

    stats = get_singing_stats(ROOM)
    jia = next(s for s in stats["singers"] if s["name"] == "甲")
    assert jia["total_sings"] == 1

    state = get_schedule_state(ROOM)
    assert state["scheduled_user_id"] is None
    assert state["last_singer_id"] == a


def test_round_advances_when_everyone_sang(db):
    _clear_room()
    a = _add_user("甲")
    b = _add_user("乙")
    qa = _queue_song(a, "晴天")
    qb = _queue_song(b, "稻香")

    mark_song_sung(ROOM, queue_id=qa)
    assert get_schedule_state(ROOM)["round_no"] == 0

    mark_song_sung(ROOM, queue_id=qb)
    # 两个有歌的人都唱过了 -> 进入下一轮
    assert get_schedule_state(ROOM)["round_no"] == 1


def test_demo_scenario_matches_design_doc(db):
    """设计文档里的四人场景，下一位必须是赵六。"""
    from database.init_data import seed_demo_scenario

    _clear_room()
    seed_demo_scenario(ROOM)

    result = schedule_next_singer(ROOM, apply=False)
    assert result["next_singer"]["name"] == "赵六"
    assert _names(result["order"]) == ["赵六", "李四", "王五", "张三"]


def test_ranking_is_deterministic(db):
    _clear_room()
    for name in ("甲", "乙", "丙"):
        uid = _add_user(name)
        _queue_song(uid, "晴天")

    first = _names(rank_fair_order(ROOM)["candidates"])
    second = _names(rank_fair_order(ROOM)["candidates"])
    assert first == second
