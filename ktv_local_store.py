"""KTV local SQLite storage + WorkBuddy Cloud SDK compatible handlers.

WorkBuddy SDK 的 cloud.database.* 方法最终发 POST 到 /.cloud/database/rest，
body 格式大致是 JSON-RPC 风格：{id, method: "from", params: {table, query}}
或者直接就是操作描述对象。这个模块接收 Flask 传来的 JSON body，
执行 SQLite CRUD，返回 WorkBuddy 兼容的 {data, error} 格式。

所有数据存在 ./ktv_local.db（本地 SQLite 文件）。
"""

import json
import os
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


def _conn():
    """Get SQLite connection with row_factory for dict-like access."""
    conn = sqlite3.connect(str(_DB_PATH))
    conn.row_factory = sqlite3.Row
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
]


def ensure_schema():
    """Create all tables if missing."""
    conn = _conn()
    try:
        for ddl in _SCHEMA:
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
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _row_to_dict(row):
    if row is None:
        return None
    return dict(row)


def _rows_to_list(rows):
    return [dict(r) for r in rows]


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

    # Determine operation type from merged keys
    has_delete = bool(query.get("delete")) or "delete" in query
    has_select = "select" in query and not has_delete
    has_insert = ("values" in query or "data" in query) and not has_select and not has_delete
    has_update = ("updates" in query or "set" in query) and ("where" in query or "eq" in query)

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

        # Build query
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
        rows = _rows_to_list(cur.fetchall())

        # maybeSingle() — return single row or null
        if query.get("maybeSingle") or (query.get("limit") == 1 and not query.get("order")):
            return {"data": rows[0] if rows else None, "error": None}

        return {"data": rows, "error": None}
    except sqlite3.Error as e:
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

        cur = conn.execute(f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders})", vals)
        conn.commit()

        # Return inserted row (WorkBuddy .insert({...}).select() pattern)
        new_id = cur.lastrowid
        row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", [new_id]).fetchone()

        # For queue items, also auto-assign position = current max + 1
        if table == "ktv_room_queue" and "room_code" in data:
            conn.execute(
                "UPDATE ktv_room_queue SET position = COALESCE((SELECT MAX(position) FROM ktv_room_queue WHERE room_code=? AND status='waiting'), -1) + 1 WHERE id = ?",
                [data["room_code"], new_id]
            )
            conn.commit()
            row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", [new_id]).fetchone()

        return {"data": [_row_to_dict(row)] if row else None, "error": None}
    except sqlite3.IntegrityError as e:
        # Map to WorkBuddy unique constraint error code 23505
        err_code = "23505" if "UNIQUE" in str(e).upper() or "unique" in str(e).lower() else "23503"
        return _error(err_code, str(e))
    except sqlite3.Error as e:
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
    except sqlite3.Error as e:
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
    except sqlite3.Error as e:
        return _error("db_error", str(e))
    finally:
        conn.close()


# ------------------------------------------------------------
# Schema introspection (used for auto-fill defaults)
# ------------------------------------------------------------
_TABLE_CACHE = {}


def _table_cols(table: str) -> list[str]:
    if table not in _TABLE_CACHE:
        conn = _conn()
        try:
            cur = conn.execute(f"PRAGMA table_info({table})")
            _TABLE_CACHE[table] = [r[1] for r in cur.fetchall()]
        finally:
            conn.close()
    return _TABLE_CACHE[table]


# ------------------------------------------------------------
# Error format
# ------------------------------------------------------------
def _error(code: str, msg: str) -> dict:
    return {"data": None, "error": {"code": code, "message": msg}}
