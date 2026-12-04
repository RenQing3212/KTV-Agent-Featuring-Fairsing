"""数据库连接与建表。

设计原则：每次操作都新建连接（Streamlit 多线程下最安全的做法），
连接上下文管理器统一负责 commit / rollback / close。
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# 默认数据库文件放在 data/ 目录下，可通过环境变量 KTV_DB_PATH 覆盖（测试用）
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ktv.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS songs (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    artist      TEXT NOT NULL,
    language    TEXT NOT NULL,
    genre       TEXT NOT NULL,
    difficulty  INTEGER NOT NULL DEFAULT 1,
    duration    INTEGER NOT NULL DEFAULT 240,
    tags        TEXT NOT NULL DEFAULT '[]',
    year        INTEGER,
    popularity  INTEGER NOT NULL DEFAULT 0,
    preview_url TEXT NOT NULL DEFAULT '',
    artwork_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS users (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id   INTEGER NOT NULL,
    name      TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'active',
    joined_at TEXT NOT NULL,
    UNIQUE (room_id, name)
);

CREATE TABLE IF NOT EXISTS queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id     INTEGER NOT NULL,
    song_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    muted       INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS singing_records (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    song_id INTEGER NOT NULL,
    queue_id INTEGER,
    round_no INTEGER NOT NULL DEFAULT 0,
    sung_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_state (
    room_id            INTEGER PRIMARY KEY,
    round_no           INTEGER NOT NULL DEFAULT 0,
    last_singer_id     INTEGER,
    scheduled_user_id  INTEGER,
    scheduled_at       TEXT,
    updated_at         TEXT
);

CREATE INDEX IF NOT EXISTS idx_queue_room   ON queue (room_id, status);
CREATE INDEX IF NOT EXISTS idx_records_room ON singing_records (room_id, user_id);
CREATE INDEX IF NOT EXISTS idx_users_room   ON users (room_id, status);

CREATE TABLE IF NOT EXISTS room_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id    INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    actor      TEXT NOT NULL DEFAULT '',
    detail     TEXT NOT NULL DEFAULT '',
    at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_room_events_room ON room_events (room_id, id);
"""


def get_db_path() -> Path:
    """返回当前使用的数据库文件路径。"""
    return Path(os.getenv("KTV_DB_PATH") or DEFAULT_DB_PATH)


@contextmanager
def get_conn():
    """打开一个数据库连接，退出时自动提交或回滚。"""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    # WAL 模式：多人同时点歌时读写不互斥，显著降低 database is locked 概率；
    # busy_timeout 让写冲突时等待重试，而不是立即报错。
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> Path:
    """建库建表（幂等），返回数据库路径。"""
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
    return get_db_path()


def _migrate(conn: sqlite3.Connection) -> None:
    """对已存在的旧库做字段补齐（ALTER TABLE 幂等处理）。"""
    songs_cols = {r["name"] for r in conn.execute("PRAGMA table_info(songs)").fetchall()}
    for col, ddl in (
        ("preview_url", "TEXT NOT NULL DEFAULT ''"),
        ("artwork_url", "TEXT NOT NULL DEFAULT ''"),
    ):
        if col not in songs_cols:
            conn.execute(f"ALTER TABLE songs ADD COLUMN {col} {ddl}")


def drop_all() -> None:
    """清空所有业务表，用于演示重置或测试。

    只删除当前确实存在的表——device_states / device_events 由 CPS 仿真模块
    懒加载创建，干净的测试库里可能还没有，直接 DELETE 会报错。
    """
    with get_conn() as conn:
        existing = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in (
            "room_events", "device_states", "device_events",
            "singing_records", "queue", "users", "songs", "rooms", "schedule_state",
        ):
            if table in existing:
                conn.execute(f"DELETE FROM {table}")
