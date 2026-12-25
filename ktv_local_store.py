"""KTV storage layer + WorkBuddy Cloud SDK compatible handlers.

WorkBuddy SDK 的 cloud.database.* 方法最终发 POST 到 /.cloud/database/rest，
body 格式大致是 JSON-RPC 风格：{id, method: "from", params: {table, query}}
或者直接就是操作描述对象。这个模块接收 Flask 传来的 JSON body，
执行 SQL CRUD，返回 WorkBuddy 兼容的 {data, error} 格式。

双后端自动切换（SQL 方言完全一致，业务代码零改动）：
  - 配了环境变量 TURSO_DATABASE_URL（+TURSO_AUTH_TOKEN）→ 连 Turso 云端 libSQL，
    容器重建/重新部署数据都在，满足永久持久化；
  - 没配 → 回退本地 ./ktv_local.db（SQLite 文件），本地开发不受影响。
"""

import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

# ------------------------------------------------------------
# Paths
# ------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).parent.parent
_DB_PATH = _PROJECT_ROOT / "ktv_local.db"

# ------------------------------------------------------------
# Backend selection: Turso cloud libSQL vs local SQLite file
# ------------------------------------------------------------
_TURSO_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()
_TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
USE_REMOTE_DB = bool(_TURSO_URL)


if USE_REMOTE_DB:
    import libsql  # type: ignore

    # 稳定版 libsql 驱动把所有 SQL 错误（含 UNIQUE 约束冲突、缺表等）都抛成内置
    # ValueError；libsql.Error 是独立基类、并不参与这些错误的继承链，两者都要兜住。
    # 没有专属 IntegrityError，唯一约束靠报错文案里的 "UNIQUE" 关键字区分。
    _DB_ERRORS = tuple(
        x for x in (getattr(libsql, "Error", None), ValueError)
        if isinstance(x, type)
    )
    _INTEGRITY_ERRORS = _DB_ERRORS
else:
    _DB_ERRORS = (sqlite3.Error,)
    _INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


def _conn():
    """Get a DB connection. Turso remote when configured, else local SQLite."""
    if USE_REMOTE_DB:
        # libSQL 远程连接：每条 SQL 走 HTTPS，数据独立于 Render 容器生命周期。
        # auth_token 缺省给空串（与驱动签名默认值一致），本地 file: 库不需要 token。
        return libsql.connect(database=_TURSO_URL, auth_token=_TURSO_TOKEN)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.row_factory = sqlite3.Row
    # 远程 libSQL 不接受文件级 PRAGMA，仅本地模式设置
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ------------------------------------------------------------
# Schema
# ------------------------------------------------------------
_SCHEMA = [
    # Rooms
    """CREATE TABLE IF NOT EXISTS ktv_rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_code TEXT UNIQUE NOT NULL,
        name TEXT,
        owner_id TEXT,
        fair_mode INTEGER DEFAULT 0,
        created_at TEXT
    )""",
    # User profiles
    """CREATE TABLE IF NOT EXISTS ktv_user_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id TEXT UNIQUE NOT NULL,
        display_name TEXT,
        login_id TEXT UNIQUE,
        password_hash TEXT,
        updated_at TEXT
    )""",
    # Room members
    """CREATE TABLE IF NOT EXISTS ktv_room_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_code TEXT NOT NULL,
        user_id TEXT NOT NULL,
        display_name TEXT,
        active INTEGER DEFAULT 1,
        joined_at TEXT,
        updated_at TEXT,
        UNIQUE(room_code, user_id)
    )""",
    # Queue
    """CREATE TABLE IF NOT EXISTS ktv_room_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_code TEXT NOT NULL,
        user_id TEXT NOT NULL,
        song_title TEXT NOT NULL,
        artist TEXT,
        duration INTEGER,
        singer TEXT,
        position INTEGER,
        pinned INTEGER DEFAULT 0,
        status TEXT DEFAULT 'waiting',
        created_at TEXT,
        finished_at TEXT
    )""",
    # Events
    """CREATE TABLE IF NOT EXISTS ktv_room_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_code TEXT NOT NULL,
        user_id TEXT,
        kind TEXT,
        message TEXT,
        created_at TEXT
    )""",
    # User songs history
    """CREATE TABLE IF NOT EXISTS ktv_user_songs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id TEXT,
        song_title TEXT,
        artist TEXT
    )""",
    # User favorites
    """CREATE TABLE IF NOT EXISTS ktv_user_favorites (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id TEXT,
        song_title TEXT UNIQUE
    )""",
    # Sessions (auth)
    """CREATE TABLE IF NOT EXISTS ktv_sessions (
        token TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        created_at TEXT,
        expires_at TEXT
    )""",
    # OTP cache (registration)
    """CREATE TABLE IF NOT EXISTS ktv_otp_cache (
        account TEXT PRIMARY KEY,
        code TEXT,
        purpose TEXT,
        created_at TEXT,
        expires_at TEXT
    )""",
    # Agent tasks (Phase 3: Task Manager)
    # request_id UNIQUE → 请求级幂等：同一次请求重试不重复建任务；
    # 不同 request_id 即使同标题也允许新建。
    """CREATE TABLE IF NOT EXISTS ktv_agent_tasks (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id         TEXT UNIQUE NOT NULL,
        request_id      TEXT UNIQUE,
        room_code       TEXT NOT NULL,
        user_id         TEXT NOT NULL,
        user_name       TEXT NOT NULL,
        title           TEXT NOT NULL,
        description     TEXT,
        task_type       TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'pending',
        progress        INTEGER NOT NULL DEFAULT 0,
        progress_note   TEXT,
        payload_json    TEXT,
        result_json     TEXT,
        error_message   TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        completed_at    TEXT
    )""",
]

# Phase 3: 索引（CREATE INDEX IF NOT EXISTS，幂等执行）
_SCHEMA_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_tasks_room ON ktv_agent_tasks(room_code, status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_user ON ktv_agent_tasks(user_id, status)",
]


def _parse_schema_cols() -> dict:
    """Parse column names from the CREATE TABLE statements above.

    Used as fallback when PRAGMA table_info is unavailable (remote libSQL).
    """
    out = {}
    for ddl in _SCHEMA:
        m = re.search(r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\)",
                      ddl, re.S | re.I)
        if not m:
            continue
        table, body = m.group(1), m.group(2)
        cols = []
        for raw in body.splitlines():
            line = raw.strip().rstrip(",").strip()
            if not line:
                continue
            head = line.split()[0].upper()
            if head in ("UNIQUE", "PRIMARY", "FOREIGN", "CONSTRAINT", "CHECK"):
                continue
            cols.append(line.split()[0])
        out[table] = cols
    return out


_SCHEMA_COLS = _parse_schema_cols()


def ensure_schema():
    """Create all tables if missing."""
    conn = _conn()
    try:
        for ddl in _SCHEMA:
            conn.execute(ddl)
        # Phase 3: 索引（CREATE INDEX IF NOT EXISTS）
        for ddl in _SCHEMA_INDEXES:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()


# Auto-init on import
ensure_schema()


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def _now_iso():
    # Store as Beijing time (UTC+8) with explicit offset so browsers don't
    # misinterpret naive ISO strings as UTC. This is critical for queue
    # "wait time" calculation — otherwise Date.parse sees 11:45:13Z when
    # the user meant 11:45 Beijing time, yielding +8h = 480 min drift.
    import datetime as _dt
    beijing = _dt.timezone(_dt.timedelta(hours=8))
    return _dt.datetime.now(beijing).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _row_to_dict(cur, row):
    """Normalize a driver row to a plain dict.

    sqlite3 backend returns sqlite3.Row (dict-like directly); libsql returns
    plain tuples, so column names must come from cursor.description (DB-API).
    """
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    cols = [d[0] for d in (getattr(cur, "description", None) or [])]
    return dict(zip(cols, row))


def _rows_to_list(cur, rows):
    if not rows:
        return []
    if isinstance(rows[0], sqlite3.Row):
        return [dict(r) for r in rows]
    cols = [d[0] for d in (getattr(cur, "description", None) or [])]
    return [dict(zip(cols, r)) for r in rows]


def _make_id():
    return str(uuid.uuid4()).replace("-", "")[:12]


def _make_session_token():
    return "sb_" + uuid.uuid4().hex + uuid.uuid4().hex[:16]


# ------------------------------------------------------------
# WorkBuddy database.rest handler
# ------------------------------------------------------------
def handle_database_rest(body: dict) -> dict:
    """Dispatch a cloud.database.* request to the right SQLite operation.

    WorkBuddy SDK chains like:
      .from("ktv_rooms").select("*").eq("room_code","abc")    → body = {table, query: {select, eq}}
      .from("ktv_rooms").insert({...}).select()                → body = {table, data: {...}}
      .from("ktv_rooms").update({...}).eq("id",1)               → body = {table, updates/set, eq}
      .from("ktv_rooms").delete().eq("id",1)                    → body = {table, delete: true, eq}

    Sometimes JSON-RPC envelope wraps everything: {method, params: {...}}
    """
    # Unwrap JSON-RPC envelope if present
    params = body.get("params") if isinstance(body.get("params"), dict) else body
    if "table" not in params and isinstance(body, dict) and "table" in body:
        params = body

    table = params.get("table") or params.get("from") or ""
    if not table:
        return _error("invalid_request", "missing table")

    # Merge query sub-object with top-level operation fields
    # SDK sometimes nests filters in query, sometimes puts them flat
    query = dict(params.get("query") or {})
    for key in ("select", "eq", "where", "order", "limit", "data", "updates", "set",
                "delete", "values", "maybeSingle", "ascending"):
        if key in params and key not in query:
            query[key] = params[key]

    # Determine operation type from merged keys.
    # IMPORTANT: write ops take precedence over .select() (WorkBuddy SDK lets
    # you chain .insert({...}).select() / .update({...}).select() — both
    # produce a body that carries BOTH data/updates AND select keys).
    has_delete = bool(query.get("delete")) or "delete" in query
    has_insert = ("values" in query or "data" in query) and not has_delete
    has_update = ("updates" in query or "set" in query) and ("where" in query or "eq" in query)
    has_select = "select" in query and not has_delete and not has_insert and not has_update

    if has_delete:
        return _db_delete(table, query)
    elif has_update:
        return _db_update(table, query)
    elif has_insert:
        return _db_insert(table, query)
    elif has_select:
        return _db_select(table, query)
    elif "eq" in query or "where" in query:
        # Select with filters but no explicit select field
        return _db_select(table, query)
    else:
        return _error("invalid_request", f"unrecognized operation: {list(query.keys())}")


def _parse_filters(query: dict) -> tuple[str, list]:
    """Extract WHERE clause conditions from WorkBuddy-style query dict.

    Supports: eq, where, neq, gt, lt, like, limit, order, ascending
    """
    clauses = []
    args = []

    # .eq("col", "val") translates to {"eq": {"col": "val"}}
    if "eq" in query and isinstance(query["eq"], dict):
        for col, val in query["eq"].items():
            clauses.append(f"{col} = ?")
            args.append(val)

    # .where("col", "op", "val") → {"where": [["col","op","val"], ...]}
    if "where" in query:
        w = query["where"]
        if isinstance(w, list):
            for cond in w:
                if isinstance(cond, list) and len(cond) >= 3:
                    col, op, val = cond[0], cond[1].upper(), cond[2]
                    # Map WorkBuddy operators to SQLite
                    op_map = {"EQ": "=", "NEQ": "!=", "GT": ">", "LT": "<", "GTE": ">=", "LTE": "<=",
                              "LIKE": "LIKE", "IS": "IS", "IN": "IN"}
                    sql_op = op_map.get(op, "=")
                    clauses.append(f"{col} {sql_op} ?")
                    args.append(val)
        elif isinstance(w, dict):
            for col, val in w.items():
                clauses.append(f"{col} = ?")
                args.append(val)

    return (" AND ".join(clauses), args) if clauses else ("", [])


def _db_select(table: str, query: dict) -> dict:
    conn = _conn()
    try:
        where_sql, args = _parse_filters(query)

        # Columns
        select_cols = query.get("select") or "*"
        if isinstance(select_cols, str) and select_cols != "*":
            cols = [c.strip() for c in select_cols.split(",")]
        elif isinstance(select_cols, list):
            cols = select_cols
        else:
            cols = ["*"]
        cols_sql = ", ".join(cols)

        # Build query — favorites table always DISTINCT to dedupe accidental inserts
        if table == "ktv_user_favorites":
            sql = f"SELECT DISTINCT {cols_sql} FROM {table}"
        else:
            sql = f"SELECT {cols_sql} FROM {table}"
        if where_sql:
            sql += f" WHERE {where_sql}"

        # Order
        if "order" in query:
            order_info = query["order"]
            if isinstance(order_info, dict):
                for col, spec in order_info.items():
                    asc = spec.get("ascending", True) if isinstance(spec, dict) else True
                    sql += f" ORDER BY {col} {'ASC' if asc else 'DESC'}"
                    break  # WorkBuddy order uses single primary column
            elif isinstance(order_info, str):
                sql += f" ORDER BY {order_info}"

        # Limit
        if "limit" in query:
            sql += f" LIMIT {int(query['limit'])}"

        cur = conn.execute(sql, args)
        rows = _rows_to_list(cur, cur.fetchall())

        # maybeSingle() — return single row or null
        if query.get("maybeSingle") or (query.get("limit") == 1 and not query.get("order")):
            return {"data": rows[0] if rows else None, "error": None}

        return {"data": rows, "error": None}
    except _DB_ERRORS as e:
        return _error("db_error", str(e))
    finally:
        conn.close()


def _db_insert(table: str, query: dict) -> dict:
    conn = _conn()
    try:
        # WorkBuddy .insert({...}).select() → query has "data" field
        # Or sometimes "values"
        data = query.get("data") or query.get("values") or {}
        if isinstance(data, list):
            # Batch insert not used by frontend — handle first only
            data = data[0] if data else {}

        # Auto-fill timestamp fields
        now = _now_iso()
        col_defaults = {
            "created_at": now,
            "updated_at": now,
            "position": 0,
            "status": "waiting",
            "active": 1,
            "pinned": 0,
            "duration": 240,
            "fair_mode": 0,
            "finished_at": None,
        }
        for col, default in col_defaults.items():
            if col not in data and col in [c for c in _table_cols(table)]:
                data[col] = default

        cols = list(data.keys())
        vals = [data[c] for c in cols]
        placeholders = ", ".join(["?"] * len(cols))
        cols_sql = ", ".join(cols)

        conn.execute(f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders})", vals)
        conn.commit()

        # Return inserted row (WorkBuddy .insert({...}).select() pattern)
        # last_insert_rowid() 在 sqlite3 与 libSQL 上均可移植（cur.lastrowid 并非所有驱动都支持）
        new_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        sel = conn.execute(f"SELECT * FROM {table} WHERE id = ?", [new_id])
        row = sel.fetchone()

        # For queue items, also auto-assign position = current max + 1
        if table == "ktv_room_queue" and "room_code" in data:
            conn.execute(
                "UPDATE ktv_room_queue SET position = COALESCE((SELECT MAX(position) FROM ktv_room_queue WHERE room_code=? AND status='waiting'), -1) + 1 WHERE id = ?",
                [data["room_code"], new_id]
            )
            conn.commit()
            sel = conn.execute(f"SELECT * FROM {table} WHERE id = ?", [new_id])
            row = sel.fetchone()

        return {"data": [_row_to_dict(sel, row)] if row else None, "error": None}
    except _INTEGRITY_ERRORS as e:
        # Map to WorkBuddy unique constraint error code 23505
        err_code = "23505" if "UNIQUE" in str(e).upper() or "unique" in str(e).lower() else "23503"
        return _error(err_code, str(e))
    except _DB_ERRORS as e:
        return _error("db_error", str(e))
    finally:
        conn.close()


def _db_update(table: str, query: dict) -> dict:
    conn = _conn()
    try:
        data = query.get("updates") or query.get("data") or {}
        if not data:
            return _error("invalid_request", "update missing data/updates")

        # Auto-timestamp
        if "updated_at" in [c for c in _table_cols(table)]:
            data.setdefault("updated_at", _now_iso())

        where_sql, args = _parse_filters(query)
        if not where_sql:
            return _error("invalid_request", "update needs WHERE")

        set_clause = ", ".join([f"{k} = ?" for k in data.keys()])
        vals = list(data.values()) + args

        cur = conn.execute(f"UPDATE {table} SET {set_clause} WHERE {where_sql}", vals)
        conn.commit()

        return {"data": {"affected_rows": cur.rowcount}, "error": None}
    except _DB_ERRORS as e:
        return _error("db_error", str(e))
    finally:
        conn.close()


def _db_delete(table: str, query: dict) -> dict:
    conn = _conn()
    try:
        where_sql, args = _parse_filters(query)
        if not where_sql:
            return _error("invalid_request", "delete needs WHERE")

        cur = conn.execute(f"DELETE FROM {table} WHERE {where_sql}", args)
        conn.commit()

        return {"data": {"affected_rows": cur.rowcount}, "error": None}
    except _DB_ERRORS as e:
        return _error("db_error", str(e))
    finally:
        conn.close()


# ------------------------------------------------------------
# Schema introspection (used for auto-fill defaults)
# ------------------------------------------------------------
_TABLE_CACHE = {}


def _table_cols(table: str) -> list[str]:
    if table not in _TABLE_CACHE:
        try:
            conn = _conn()
            try:
                cur = conn.execute(f"PRAGMA table_info({table})")
                cols = [r[1] for r in cur.fetchall()]
            finally:
                conn.close()
            # 远程 libSQL 可能不支持 PRAGMA table_info，回退到 DDL 解析结果
            _TABLE_CACHE[table] = cols or _SCHEMA_COLS.get(table, [])
        except _DB_ERRORS:
            _TABLE_CACHE[table] = _SCHEMA_COLS.get(table, [])
    return _TABLE_CACHE[table]


# ------------------------------------------------------------
# Error format
# ------------------------------------------------------------
def _error(code: str, msg: str) -> dict:
    return {"data": None, "error": {"code": code, "message": msg}}


# ====================================================================
# 高层业务函数 —— Agent 工具层直接调用
# ====================================================================
# 这些函数封装 ktv_local_store 的通用 CRUD，给 agent/cloud_tools.py
# 提供语义清晰、返回值稳定的高层接口。Agent 通过它们执行真实 DB
# 操作，不再依赖前端传递的队列快照或 intent 机制。

def get_room_members(room_code: str) -> list[dict]:
    """获取房间所有成员 (包括 active 和已离开的)。"""
    if not room_code:
        return []
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT id, user_id, display_name, active, joined_at FROM ktv_room_members WHERE room_code=? ORDER BY id ASC",
            [room_code],
        )
        return _rows_to_list(cur, cur.fetchall())
    finally:
        conn.close()


def get_active_members(room_code: str) -> list[dict]:
    """获取当前活跃成员 (active=1)。"""
    return [m for m in get_room_members(room_code) if int(m.get("active", 1)) == 1]


def get_queue(room_code: str) -> list[dict]:
    """获取当前房间歌曲队列，按 position ASC 排序。"""
    if not room_code:
        return []
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT * FROM ktv_room_queue WHERE room_code=? ORDER BY position ASC, id ASC",
            [room_code],
        )
        return _rows_to_list(cur, cur.fetchall())
    finally:
        conn.close()


def add_song_to_queue(
    room_code: str, song_title: str, user_id: str, artist: str = "",
    singer: str = "", duration: int = 240,
) -> dict:
    """向队列添加一首歌。返回 {ok, id, position, message}。"""
    if not room_code or not song_title or not user_id:
        return {"ok": False, "message": "缺少必要参数 (room_code / song_title / user_id)"}

    conn = _conn()
    try:
        # 自动分配 position
        pos_row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM ktv_room_queue WHERE room_code=?",
            [room_code],
        ).fetchone()
        next_pos = pos_row[0] if isinstance(pos_row, (list, tuple)) else (pos_row or [0])[0]

        conn.execute(
            """INSERT INTO ktv_room_queue
               (room_code, user_id, song_title, artist, duration, singer, position, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?)""",
            [room_code, user_id, song_title, artist or "", duration, singer or "", next_pos, _now_iso()],
        )
        conn.commit()
        new_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        return {
            "ok": True,
            "id": new_id,
            "position": next_pos,
            "song_title": song_title,
            "message": f"已添加《{song_title}》",
        }
    except _INTEGRITY_ERRORS as e:
        return {"ok": False, "message": f"添加失败 (约束冲突): {e}"}
    except _DB_ERRORS as e:
        return {"ok": False, "message": f"添加失败: {e}"}
    finally:
        conn.close()


def add_songs_to_queue_batch(
    room_code: str, song_titles: list[str], user_id: str,
) -> dict:
    """批量加歌。返回 {ok, added, failed, message}。"""
    if not song_titles:
        return {"ok": False, "added": [], "failed": [], "message": "没有歌曲可添加"}

    added, failed = [], []
    for title in song_titles:
        result = add_song_to_queue(room_code, title, user_id)
        if result.get("ok"):
            added.append({"id": result["id"], "title": title, "position": result["position"]})
        else:
            failed.append({"title": title, "reason": result.get("message", "未知错误")})

    return {
        "ok": len(added) > 0,
        "added": added,
        "failed": failed,
        "message": f"成功添加 {len(added)} 首，失败 {len(failed)} 首",
    }


def remove_song_from_queue(
    room_code: str, song_title: str = "", queue_id: int | None = None, user_id: str = "",
) -> dict:
    """从队列删歌。返回 {ok, deleted_id, deleted_title, message}。"""
    if not room_code:
        return {"ok": False, "message": "缺少 room_code"}
    if not song_title and queue_id is None:
        return {"ok": False, "message": "需要指定 song_title 或 queue_id"}

    conn = _conn()
    try:
        # 定位目标行
        row = None
        if queue_id is not None:
            cur = conn.execute(
                "SELECT * FROM ktv_room_queue WHERE id=? AND room_code=?",
                [queue_id, room_code],
            )
            row = cur.fetchone()
        elif song_title:
            cur = conn.execute(
                "SELECT * FROM ktv_room_queue WHERE room_code=? AND song_title=? ORDER BY position ASC LIMIT 1",
                [room_code, song_title],
            )
            row = cur.fetchone()

        if not row:
            return {"ok": False, "message": "队列里没找到这首歌"}

        # user_id 权限校验 (如果指定了 user_id)
        target_user = row["user_id"] if isinstance(row, sqlite3.Row) else dict(row).get("user_id")
        if user_id and str(target_user) != str(user_id):
            return {"ok": False, "message": "这首歌不是你点的，无法删除"}

        target_id = row["id"] if isinstance(row, sqlite3.Row) else dict(row).get("id")
        target_title = row["song_title"] if isinstance(row, sqlite3.Row) else dict(row).get("song_title")

        conn.execute("DELETE FROM ktv_room_queue WHERE id=?", [target_id])
        conn.commit()

        # 重新整理 position
        conn.execute(
            """UPDATE ktv_room_queue
               SET position = (SELECT COUNT(*) FROM ktv_room_queue q2
                              WHERE q2.room_code = ktv_room_queue.room_code
                                AND q2.position <= ktv_room_queue.position) - 1
               WHERE room_code=?""",
            [room_code],
        )
        conn.commit()

        return {"ok": True, "deleted_id": target_id, "deleted_title": target_title,
                "message": f"已删除《{target_title}》"}
    except _DB_ERRORS as e:
        return {"ok": False, "message": f"删除失败: {e}"}
    finally:
        conn.close()


def get_singing_records(room_code: str) -> list[dict]:
    """获取房间演唱历史 (从 ktv_room_events 中 type='song_finished' 提取)。"""
    if not room_code:
        return []
    conn = _conn()
    try:
        cur = conn.execute(
            "SELECT * FROM ktv_room_events WHERE room_code=? AND kind='song_finished' ORDER BY created_at DESC",
            [room_code],
        )
        return _rows_to_list(cur, cur.fetchall())
    finally:
        conn.close()


def append_room_event(room_code: str, kind: str, user_id: str, message: str) -> dict:
    """写入一条房间事件 (用于 FairSing 记录演唱历史)。"""
    conn = _conn()
    try:
        conn.execute(
            """INSERT INTO ktv_room_events (room_code, user_id, kind, message, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            [room_code, user_id, kind, message, _now_iso()],
        )
        conn.commit()
        return {"ok": True}
    except _DB_ERRORS as e:
        return {"ok": False, "message": str(e)}
    finally:
        conn.close()


def get_playback_state(room_code: str) -> dict:
    """获取当前播放状态: 队首 (正在唱) + 待唱队列。"""
    queue = get_queue(room_code)
    singing = queue[0] if queue else None
    waiting = queue[1:] if len(queue) > 1 else []
    return {
        "singing": singing,
        "waiting_count": len(waiting),
        "total": len(queue),
    }


def mark_song_sung(room_code: str, song_title: str = "", queue_id: int | None = None) -> dict:
    """标记一首歌为已唱完：删除队列项 + 写入演唱历史事件。"""
    queue = get_queue(room_code)
    if not queue:
        return {"ok": False, "message": "队列是空的，没有可标记的歌曲"}

    target = None
    if queue_id is not None:
        target = next((q for q in queue if int(q.get("id")) == int(queue_id)), None)
    elif song_title:
        key = song_title.strip().strip("《》")
        target = next((q for q in queue if q.get("song_title") == key or key in q.get("song_title", "")), None)
    else:
        target = queue[0]  # 默认标记队首

    if not target:
        return {"ok": False, "message": "没找到这首歌"}

    user_id = str(target.get("user_id") or "")
    title = target.get("song_title", "")
    # 用 user_id 找 display_name
    members = get_room_members(room_code)
    member_name = title  # 兜底: 显示歌名
    for m in members:
        if str(m.get("user_id") or "") == user_id:
            member_name = m.get("display_name") or user_id
            break

    # 从队列删除
    del_result = remove_song_from_queue(room_code, queue_id=int(target.get("id")))
    if not del_result.get("ok"):
        return del_result

    # 写入演唱历史事件
    append_room_event(room_code, "song_finished", user_id, f"{member_name} 唱了《{title}》")

    return {
        "ok": True,
        "title": title,
        "singer": member_name,
        "user_id": user_id,
        "message": f"已记录 {member_name} 的《{title}》",
    }


# ====================================================================
# Agent 任务管理底层 CRUD (Phase 3)
# ====================================================================
# 这些函数直接操作 ktv_agent_tasks 表，不做业务校验。
# 权限校验 / request_id 幂等 / 生命周期限制在 agent/tasks.py 业务层处理。

TASK_STATUSES = {"pending", "running", "completed", "failed", "cancelled"}
TASK_TYPES = {"song_recommend", "queue_management", "fairsing_schedule",
              "playback_control", "room_management", "custom"}


def task_create_row(
    task_id: str, room_code: str, user_id: str, user_name: str,
    title: str, description: str, task_type: str,
    request_id: str | None = None, payload_json: str | None = None,
) -> dict:
    """插入一条任务记录。request_id 冲突时返回已存在的任务（幂等）。"""
    now = _now_iso()
    conn = _conn()
    try:
        # 先查 request_id 幂等
        if request_id:
            cur = conn.execute(
                "SELECT * FROM ktv_agent_tasks WHERE request_id=?",
                [request_id],
            )
            row = cur.fetchone()
            if row:
                return {"ok": True, "idempotent_hit": True, "task": _row_to_dict(row)}

        conn.execute(
            """INSERT INTO ktv_agent_tasks
               (task_id, request_id, room_code, user_id, user_name, title,
                description, task_type, status, progress, payload_json,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?)""",
            [task_id, request_id, room_code, user_id, user_name, title,
             description, task_type, payload_json, now, now],
        )
        conn.commit()
        cur = conn.execute("SELECT * FROM ktv_agent_tasks WHERE task_id=?", [task_id])
        row = cur.fetchone()
        return {"ok": True, "idempotent_hit": False, "task": _row_to_dict(row)}
    except _INTEGRITY_ERRORS as e:
        # request_id 唯一约束冲突 → 并发下的幂等命中
        if "request_id" in str(e) or "UNIQUE" in str(e).upper():
            cur = conn.execute(
                "SELECT * FROM ktv_agent_tasks WHERE request_id=?", [request_id]
            )
            row = cur.fetchone()
            if row:
                return {"ok": True, "idempotent_hit": True, "task": _row_to_dict(row)}
        return {"ok": False, "message": f"创建任务失败: {e}"}
    except _DB_ERRORS as e:
        return {"ok": False, "message": f"创建任务失败: {e}"}
    finally:
        conn.close()


def task_list_rows(room_code: str, user_id: str | None = None,
                   status: str | None = None) -> list[dict]:
    """按 room_code 过滤的任务列表。可选 user_id / status 过滤。"""
    sql = "SELECT * FROM ktv_agent_tasks WHERE room_code=?"
    args: list = [room_code]
    if user_id:
        sql += " AND user_id=?"
        args.append(user_id)
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY created_at DESC LIMIT 100"
    conn = _conn()
    try:
        cur = conn.execute(sql, args)
        return _rows_to_list(cur, cur.fetchall())
    finally:
        conn.close()


def task_get_row(task_id: str) -> dict | None:
    conn = _conn()
    try:
        cur = conn.execute("SELECT * FROM ktv_agent_tasks WHERE task_id=?", [task_id])
        row = cur.fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def task_update_status(task_id: str, status: str,
                       progress_note: str | None = None,
                       error_message: str | None = None) -> dict:
    """更新任务状态。Phase 3 只允许 pending → cancelled。"""
    now = _now_iso()
    conn = _conn()
    try:
        sets = ["status=?", "updated_at=?"]
        args: list = [status, now]
        if progress_note is not None:
            sets.append("progress_note=?")
            args.append(progress_note)
        if error_message is not None:
            sets.append("error_message=?")
            args.append(error_message)
        if status in ("completed", "failed"):
            sets.append("completed_at=?")
            args.append(now)
        args.append(task_id)
        conn.execute(f"UPDATE ktv_agent_tasks SET {','.join(sets)} WHERE task_id=?", args)
        conn.commit()
        cur = conn.execute("SELECT * FROM ktv_agent_tasks WHERE task_id=?", [task_id])
        row = cur.fetchone()
        return {"ok": True, "task": _row_to_dict(row) if row else None}
    except _DB_ERRORS as e:
        return {"ok": False, "message": str(e)}
    finally:
        conn.close()


def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    try:
        return {d[0]: row[i] for i, d in enumerate(row.cursor_description)}
    except Exception:
        return dict(row) if hasattr(row, "keys") else {
            "id": row[0], "task_id": row[1], "request_id": row[2],
            "room_code": row[3], "user_id": row[4], "user_name": row[5],
            "title": row[6], "description": row[7], "task_type": row[8],
            "status": row[9], "progress": row[10], "progress_note": row[11],
            "payload_json": row[12], "result_json": row[13], "error_message": row[14],
            "created_at": row[15], "updated_at": row[16], "completed_at": row[17],
        }
