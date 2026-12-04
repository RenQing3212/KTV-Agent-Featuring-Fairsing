"""数据模型与仓储函数。

所有 SQL 只出现在这一层，tools/ 只调用这里的函数，
这样"业务逻辑"和"存储实现"是分离的，方便后面替换存储或做单元测试。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from database.db import get_conn


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row_to_song(row: sqlite3.Row) -> dict[str, Any]:
    song = dict(row)
    try:
        song["tags"] = json.loads(song.get("tags") or "[]")
    except json.JSONDecodeError:
        song["tags"] = []
    return song


@dataclass
class Song:
    """歌曲静态数据，用于从 JSON 导入。"""

    id: int
    title: str
    artist: str
    language: str = "中文"
    genre: str = "流行"
    difficulty: int = 1
    duration: int = 240
    tags: list[str] = field(default_factory=list)
    year: int | None = None
    popularity: int = 0
    preview_url: str = ""
    artwork_url: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Song":
        return cls(
            id=int(data["id"]),
            title=str(data["title"]),
            artist=str(data.get("artist", "")),
            language=str(data.get("language", "中文")),
            genre=str(data.get("genre", "流行")),
            difficulty=int(data.get("difficulty", 1)),
            duration=int(data.get("duration", 240)),
            tags=list(data.get("tags", [])),
            year=data.get("year"),
            popularity=int(data.get("popularity", 0)),
            preview_url=str(data.get("preview_url", "")),
            artwork_url=str(data.get("artwork_url", "")),
        )

    def to_row(self) -> tuple:
        return (
            self.id,
            self.title,
            self.artist,
            self.language,
            self.genre,
            self.difficulty,
            self.duration,
            json.dumps(self.tags, ensure_ascii=False),
            self.year,
            self.popularity,
            self.preview_url,
            self.artwork_url,
        )


# ---------------------------------------------------------------- 房间


def ensure_room(name: str, room_id: int | None = None) -> int:
    """确保房间存在，返回房间 id。"""
    with get_conn() as conn:
        if room_id is not None:
            row = conn.execute("SELECT id FROM rooms WHERE id = ?", (room_id,)).fetchone()
            if row:
                return int(row["id"])
            conn.execute(
                "INSERT INTO rooms (id, name, created_at) VALUES (?, ?, ?)",
                (room_id, name, now_iso()),
            )
            return room_id
        cur = conn.execute(
            "INSERT INTO rooms (name, created_at) VALUES (?, ?)", (name, now_iso())
        )
        return int(cur.lastrowid)


def get_room(room_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        return dict(row) if row else None


# ---------------------------------------------------------------- 歌曲


def bulk_insert_songs(songs: list[Song]) -> int:
    """批量写入歌曲（按 id 去重覆盖），返回写入条数。"""
    with get_conn() as conn:
        conn.executemany(
            """INSERT INTO songs (id, title, artist, language, genre, difficulty,
                                  duration, tags, year, popularity, preview_url, artwork_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   title=excluded.title, artist=excluded.artist,
                   language=excluded.language, genre=excluded.genre,
                   difficulty=excluded.difficulty, duration=excluded.duration,
                   tags=excluded.tags, year=excluded.year,
                   popularity=excluded.popularity,
                   preview_url=excluded.preview_url, artwork_url=excluded.artwork_url""",
            [s.to_row() for s in songs],
        )
    return len(songs)


def count_songs() -> int:
    with get_conn() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM songs").fetchone()["c"])


def query_songs(
    keyword: str = "",
    artist: str = "",
    language: str = "",
    genre: str = "",
    tag: str = "",
    difficulty_max: int | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """多条件模糊检索歌曲，按热度降序返回。"""
    sql = "SELECT * FROM songs WHERE 1=1"
    params: list[Any] = []

    if keyword:
        sql += " AND (title LIKE ? OR artist LIKE ? OR tags LIKE ?)"
        like = f"%{keyword}%"
        params += [like, like, like]
    if artist:
        sql += " AND artist LIKE ?"
        params.append(f"%{artist}%")
    if language:
        sql += " AND language = ?"
        params.append(language)
    if genre:
        sql += " AND genre = ?"
        params.append(genre)
    if tag:
        sql += " AND tags LIKE ?"
        params.append(f"%{tag}%")
    if difficulty_max is not None:
        sql += " AND difficulty <= ?"
        params.append(int(difficulty_max))

    sql += " ORDER BY popularity DESC, id ASC LIMIT ?"
    params.append(int(limit))

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_song(r) for r in rows]


def get_song(song_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
    return _row_to_song(row) if row else None


def find_song_by_title(title: str) -> dict[str, Any] | None:
    """先精确匹配，再模糊匹配（按热度取第一首）。"""
    title = title.strip()
    if not title:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM songs WHERE title = ? ORDER BY popularity DESC LIMIT 1", (title,)
        ).fetchone()
        if row:
            return _row_to_song(row)
        row = conn.execute(
            "SELECT * FROM songs WHERE title LIKE ? ORDER BY popularity DESC LIMIT 1",
            (f"%{title}%",),
        ).fetchone()
    return _row_to_song(row) if row else None


def all_songs(limit: int = 500) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM songs ORDER BY popularity DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_song(r) for r in rows]


# ---------------------------------------------------------------- 用户


def ensure_user(room_id: int, name: str) -> int:
    """按房间 + 昵称确保用户存在，返回 user_id。重复加入不会新建。"""
    name = name.strip()
    if not name:
        raise ValueError("用户昵称不能为空")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM users WHERE room_id = ? AND name = ?", (room_id, name)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE users SET status = 'active' WHERE id = ?", (int(row["id"]),)
            )
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO users (room_id, name, status, joined_at) VALUES (?, ?, 'active', ?)",
            (room_id, name, now_iso()),
        )
        return int(cur.lastrowid)


def list_users(room_id: int, only_active: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM users WHERE room_id = ?"
    if only_active:
        sql += " AND status = 'active'"
    sql += " ORDER BY id ASC"
    with get_conn() as conn:
        rows = conn.execute(sql, (room_id,)).fetchall()
    return [dict(r) for r in rows]


def get_user_by_name(room_id: int, name: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE room_id = ? AND name = ?", (room_id, name.strip())
        ).fetchone()
    return dict(row) if row else None


def set_user_status(room_id: int, name: str, status: str) -> bool:
    if status not in ("active", "left"):
        raise ValueError("status 只能是 active 或 left")
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE users SET status = ? WHERE room_id = ? AND name = ?",
            (status, room_id, name.strip()),
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------- 点歌队列


def add_queue_item(room_id: int, song_id: int, user_id: int) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO queue (room_id, song_id, user_id, status, created_at)
               VALUES (?, ?, ?, 'pending', ?)""",
            (room_id, song_id, user_id, now_iso()),
        )
        return int(cur.lastrowid)


def list_queue(room_id: int) -> list[dict[str, Any]]:
    """返回队列（含歌曲与点歌人信息），pending 在前、singing 紧随其后。"""
    sql = """
        SELECT q.id            AS queue_id,
               q.status        AS status,
               q.muted         AS muted,
               q.created_at    AS created_at,
               s.id            AS song_id,
               s.title         AS title,
               s.artist        AS artist,
               s.language      AS language,
               s.genre         AS genre,
               s.difficulty    AS difficulty,
               s.duration      AS duration,
               s.tags          AS tags,
               s.preview_url   AS preview_url,
               s.artwork_url   AS artwork_url,
               u.id            AS user_id,
               u.name          AS user_name
          FROM queue q
          JOIN songs s ON s.id = q.song_id
          JOIN users u ON u.id = q.user_id
         WHERE q.room_id = ? AND q.status IN ('pending', 'singing')
         ORDER BY CASE q.status WHEN 'singing' THEN 0 ELSE 1 END, q.id ASC
    """
    with get_conn() as conn:
        rows = conn.execute(sql, (room_id,)).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        try:
            item["tags"] = json.loads(item.get("tags") or "[]")
        except json.JSONDecodeError:
            item["tags"] = []
        items.append(item)
    return items


def pending_count(room_id: int, user_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM queue WHERE room_id = ? AND user_id = ? AND status = 'pending'",
            (room_id, user_id),
        ).fetchone()
    return int(row["c"])


def get_queue_item(queue_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM queue WHERE id = ?", (queue_id,)).fetchone()
    return dict(row) if row else None


def find_queue_items_by_title(room_id: int, title: str) -> list[dict[str, Any]]:
    sql = """
        SELECT q.*, s.title, u.name AS user_name
          FROM queue q
          JOIN songs s ON s.id = q.song_id
          JOIN users u ON u.id = q.user_id
         WHERE q.room_id = ? AND q.status IN ('pending', 'singing') AND s.title LIKE ?
         ORDER BY q.id ASC
    """
    with get_conn() as conn:
        rows = conn.execute(sql, (room_id, f"%{title.strip()}%")).fetchall()
    return [dict(r) for r in rows]


def delete_queue_item(queue_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM queue WHERE id = ? AND status IN ('pending', 'singing')", (queue_id,)
        )
        return cur.rowcount > 0


def start_singing(queue_id: int) -> bool:
    """把队列项标记为演唱中（同一房间同时只保留一首 singing）。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT room_id FROM queue WHERE id = ? AND status = 'pending'", (queue_id,)
        ).fetchone()
        if not row:
            return False
        conn.execute(
            "UPDATE queue SET status = 'pending' WHERE room_id = ? AND status = 'singing'",
            (int(row["room_id"]),),
        )
        conn.execute(
            "UPDATE queue SET status = 'singing', started_at = ? WHERE id = ?",
            (now_iso(), queue_id),
        )
        return True


def finish_queue_item(queue_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """UPDATE queue SET status = 'done', finished_at = ?
                WHERE id = ? AND status IN ('pending', 'singing')""",
            (now_iso(), queue_id),
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------- 演唱记录


def add_singing_record(
    room_id: int, user_id: int, song_id: int, queue_id: int | None, round_no: int
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO singing_records (room_id, user_id, song_id, queue_id, round_no, sung_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (room_id, user_id, song_id, queue_id, round_no, now_iso()),
        )
        return int(cur.lastrowid)


def list_records(room_id: int, user_id: int | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT r.*, s.title, s.artist, u.name AS user_name
          FROM singing_records r
          JOIN songs s ON s.id = r.song_id
          JOIN users u ON u.id = r.user_id
         WHERE r.room_id = ?
    """
    params: list[Any] = [room_id]
    if user_id is not None:
        sql += " AND r.user_id = ?"
        params.append(user_id)
    sql += " ORDER BY r.sung_at DESC, r.id DESC"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def count_sings(room_id: int, user_id: int, round_no: int | None = None) -> int:
    sql = "SELECT COUNT(*) AS c FROM singing_records WHERE room_id = ? AND user_id = ?"
    params: list[Any] = [room_id, user_id]
    if round_no is not None:
        sql += " AND round_no = ?"
        params.append(round_no)
    with get_conn() as conn:
        return int(conn.execute(sql, params).fetchone()["c"])


# ---------------------------------------------------------------- 调度状态


def get_schedule_state(room_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM schedule_state WHERE room_id = ?", (room_id,)
        ).fetchone()
        if row:
            return dict(row)
    return {
        "room_id": room_id,
        "round_no": 0,
        "last_singer_id": None,
        "scheduled_user_id": None,
        "scheduled_at": None,
        "updated_at": None,
    }


def save_schedule_state(
    room_id: int,
    round_no: int | None = None,
    last_singer_id: int | None = None,
    scheduled_user_id: int | None = None,
    scheduled_at: str | None = None,
) -> None:
    state = get_schedule_state(room_id)
    new_round = state["round_no"] if round_no is None else round_no
    new_last = state["last_singer_id"] if last_singer_id is None else last_singer_id
    new_scheduled = state["scheduled_user_id"] if scheduled_user_id is None else scheduled_user_id
    new_scheduled_at = state["scheduled_at"] if scheduled_at is None else scheduled_at

    with get_conn() as conn:
        conn.execute(
            """INSERT INTO schedule_state
                   (room_id, round_no, last_singer_id, scheduled_user_id, scheduled_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(room_id) DO UPDATE SET
                   round_no = excluded.round_no,
                   last_singer_id = excluded.last_singer_id,
                   scheduled_user_id = excluded.scheduled_user_id,
                   scheduled_at = excluded.scheduled_at,
                   updated_at = excluded.updated_at""",
            (room_id, new_round, new_last, new_scheduled, new_scheduled_at, now_iso()),
        )


def clear_scheduled_user(room_id: int) -> None:
    """清除"已安排但尚未演唱"的标记（演唱完成后调用）。"""
    with get_conn() as conn:
        conn.execute(
            """UPDATE schedule_state
                  SET scheduled_user_id = NULL, scheduled_at = NULL, updated_at = ?
                WHERE room_id = ?""",
            (now_iso(), room_id),
        )


# ---------------------------------------------------------------- 房间动态（多端共享活动流）


def get_user_name(user_id: int) -> str:
    """按 user_id 取昵称，查不到返回空串。"""
    with get_conn() as conn:
        row = conn.execute("SELECT name FROM users WHERE id = ?", (int(user_id),)).fetchone()
    return row["name"] if row else ""


def log_event(room_id: int, event_type: str, actor: str = "", detail: str = "") -> None:
    """写入一条房间动态。

    所有客户端共享同一份数据库，配合前端定时刷新，每个人都能实时看到
    "谁点了歌 / 谁唱完了 / 谁加入了房间"。
    """
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO room_events (room_id, event_type, actor, detail, at)
               VALUES (?, ?, ?, ?, ?)""",
            (room_id, event_type, (actor or "")[:40], (detail or "")[:120], now_iso()),
        )


def list_room_events(room_id: int, limit: int = 30) -> list[dict[str, Any]]:
    """返回房间最近的动态（最新在前）。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM room_events WHERE room_id = ? ORDER BY id DESC LIMIT ?",
            (room_id, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]
