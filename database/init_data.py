"""初始化数据：导入歌曲库、创建示例房间与演示用演唱记录。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from database.db import get_conn, init_db
from database.models import Song, bulk_insert_songs, count_songs, ensure_room, find_song_by_title

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SONGS_FILE = DATA_DIR / "songs.json"


def load_songs(path: Path = SONGS_FILE) -> list[Song]:
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return [Song.from_dict(item) for item in raw]


def seed_songs(force: bool = False) -> int:
    """把 data/songs.json 导入 songs 表。force=True 时覆盖更新。"""
    if count_songs() > 0 and not force:
        return 0
    return bulk_insert_songs(load_songs())


def seed_demo_room(room_id: int = 1, room_name: str = "默认包厢") -> int:
    """创建演示房间。"""
    return ensure_room(room_name, room_id=room_id)


def _minutes_ago(minutes: int) -> str:
    return (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def seed_demo_scenario(room_id: int = 1) -> None:
    """写入与设计文档一致的演示场景。

    张三 3 首（2 分钟前）、李四 1 首（8 分钟前）
    王五 2 首（5 分钟前）、赵六 1 首（12 分钟前）
    预期调度结果：赵六（次数最少且等待最久）。

    注意：先把歌曲 id 查好，再用同一个写连接完成所有插入，
    避免在写事务中另开连接导致的 "database is locked"。
    """
    plan = {
        "张三": {"sings": [20, 10, 2], "queue": ["晴天"], "sung": "稻香"},
        "李四": {"sings": [8], "queue": ["后来"], "sung": "勇气"},
        "王五": {"sings": [15, 5], "queue": ["海阔天空"], "sung": "十年"},
        "赵六": {"sings": [12], "queue": ["成都"], "sung": "知足"},
    }

    # 预解析歌曲 id（只读，独立连接）
    queue_song_ids: dict[str, int] = {}
    sung_song_ids: dict[str, int] = {}
    for cfg in plan.values():
        for title in cfg["queue"]:
            song = find_song_by_title(title)
            if song:
                queue_song_ids[title] = int(song["id"])
        song = find_song_by_title(cfg["sung"])
        if song:
            sung_song_ids[cfg["sung"]] = int(song["id"])

    now = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        for name, cfg in plan.items():
            conn.execute(
                """INSERT INTO users (room_id, name, status, joined_at)
                   VALUES (?, ?, 'active', ?)
                   ON CONFLICT(room_id, name) DO UPDATE SET status = 'active'""",
                (room_id, name, now),
            )
            user_id = int(
                conn.execute(
                    "SELECT id FROM users WHERE room_id = ? AND name = ?", (room_id, name)
                ).fetchone()["id"]
            )

            sung_id = sung_song_ids.get(cfg["sung"], 1)
            for minutes in cfg["sings"]:
                conn.execute(
                    """INSERT INTO singing_records
                           (room_id, user_id, song_id, queue_id, round_no, sung_at)
                       VALUES (?, ?, ?, NULL, 0, ?)""",
                    (room_id, user_id, sung_id, _minutes_ago(minutes)),
                )

            for title in cfg["queue"]:
                song_id = queue_song_ids.get(title)
                if song_id:
                    conn.execute(
                        """INSERT INTO queue (room_id, song_id, user_id, status, created_at)
                           VALUES (?, ?, ?, 'pending', ?)""",
                        (room_id, song_id, user_id, now),
                    )


def bootstrap(demo: bool = True) -> dict:
    """一键初始化：建表 + 导入歌曲 + 建房间 + （可选）写入演示数据。

    每次启动都按 id upsert 全量曲库（bulk_insert_songs 是幂等覆盖），
    保证 data/songs.json 的任何改动——哪怕曲目数不变（如修正繁简、补试听）——
    都能同步进现有数据库，线上已部署的库也会自动升级。
    """
    db_path = init_db()
    songs = load_songs()
    inserted = bulk_insert_songs(songs)
    room_id = seed_demo_room()
    if demo:
        with get_conn() as conn:
            existing = conn.execute(
                "SELECT COUNT(*) AS c FROM singing_records WHERE room_id = ?", (room_id,)
            ).fetchone()["c"]
        if existing == 0:
            seed_demo_scenario(room_id)
    return {"db": str(db_path), "songs_inserted": inserted, "room_id": room_id}


def reset_db(demo: bool = True) -> dict:
    """清空并重新初始化（演示前重置状态用）。"""
    from database.db import drop_all

    init_db()
    drop_all()
    return bootstrap(demo=demo)


if __name__ == "__main__":
    print(bootstrap())
