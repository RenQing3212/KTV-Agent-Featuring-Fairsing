"""KTV local auth — WorkBuddy Cloud SDK AuthModule compatible handlers.

SDK sends POST to /.cloud/auth/v1/* with JSON body. We handle:
  signUp, signIn, signOut, verification, verificationVerify,
  user/me, getSession
"""

import hashlib
import json
import random
import time
from datetime import datetime, timedelta

from ktv_local_store import (
    _conn, _now_iso, _make_session_token, _make_id, _error, ensure_schema,
)

ensure_schema()


def _hash_password(pw: str) -> str:
    """Simple SHA-256 hash (sufficient for course project)."""
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def _validate_session(token: str | None) -> dict | None:
    """Look up session, return user row or None."""
    if not token:
        return None
    conn = _conn()
    try:
        conn.row_factory = None
        # Strip "Bearer " prefix if present
        real_token = token.replace("Bearer ", "")
        cur = conn.execute(
            "SELECT s.user_id, u.display_name, u.owner_id FROM ktv_sessions s "
            "LEFT JOIN ktv_user_profiles u ON s.user_id = u.owner_id "
            "WHERE s.token = ? AND s.expires_at > ?",
            [real_token, _now_iso()]
        )
        row = cur.fetchone()
        if not row:
            return None
        return {"user_id": row[0], "display_name": row[1] or row[0], "owner_id": row[2]}
    finally:
        conn.close()


def _create_session(user_id: str) -> str:
    """Create a new session token for user."""
    token = _make_session_token()
    expires = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S")
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO ktv_sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            [token, user_id, _now_iso(), expires]
        )
        conn.commit()
    finally:
        conn.close()
    return token


def handle_auth(path: str, body: dict, headers: dict) -> dict:
    """Dispatch auth request based on path suffix.

    path looks like: v1/signup, v1/signin, v1/verification, v1/verification/verify,
                     v1/user/me, v1/user/signout, v1/session (getSession)
    """
    # Extract token from headers
    token = None
    for k, v in headers.items():
        if k.lower() in ("authorization", "x-workbuddy-session-token"):
            token = v
            break

    if path.endswith("/signup") or path.endswith("/register"):
        return _auth_signup(body)
    elif path.endswith("/signin") or path.endswith("/login"):
        return _auth_signin(body)
    elif path.endswith("/signout"):
        return _auth_signout(token)
    elif path.endswith("/verification/verify"):
        return _auth_verify_otp(body)
    elif path.endswith("/verification") or path.endswith("/otp"):
        return _auth_send_otp(body)
    elif path.endswith("/user/me") or path.endswith("/session"):
        return _auth_get_session(token)
    else:
        # Return mock empty success for unknown endpoints (SDK might call extras)
        return {"data": {}, "error": None}


def _auth_signup(body: dict) -> dict:
    """Register new user."""
    username = body.get("username") or body.get("login_id") or body.get("email") or body.get("phone")
    password = body.get("password") or body.get("code") or ""
    if not username:
        return _error("invalid_credentials", "username required")

    conn = _conn()
    try:
        conn.row_factory = None
        existing = conn.execute(
            "SELECT id FROM ktv_user_profiles WHERE login_id = ?", [username]
        ).fetchone()
        if existing:
            return _error("user_exists", f"user {username} already exists")

        uid = _make_id()
        display_name = username[:20]
        conn.execute(
            "INSERT INTO ktv_user_profiles (owner_id, display_name, login_id, password_hash, updated_at) VALUES (?, ?, ?, ?, ?)",
            [uid, display_name, username, _hash_password(password), _now_iso()]
        )
        conn.commit()
        token = _create_session(uid)
        return {
            "data": {
                "user": {"id": uid, "email": username, "display_name": display_name},
                "session": {"access_token": token, "user_id": uid},
            },
            "error": None,
        }
    finally:
        conn.close()


def _auth_signin(body: dict) -> dict:
    """Sign in with password."""
    username = body.get("username") or body.get("login_id") or body.get("email") or body.get("phone")
    password = body.get("password") or ""
    if not username:
        return _error("invalid_credentials", "username required")

    conn = _conn()
    try:
        conn.row_factory = None
        row = conn.execute(
            "SELECT owner_id, display_name, password_hash FROM ktv_user_profiles WHERE login_id = ?",
            [username]
        ).fetchone()
        if not row:
            return _error("invalid_credentials", "invalid username or password")
        uid, name, pwhash = row[0], row[1], row[2]
        if pwhash and pwhash != _hash_password(password):
            return _error("invalid_credentials", "invalid username or password")
        token = _create_session(uid)
        return {
            "data": {
                "user": {"id": uid, "email": username, "display_name": name or username},
                "session": {"access_token": token, "user_id": uid},
            },
            "error": None,
        }
    finally:
        conn.close()


def _auth_signout(token: str | None) -> dict:
    if not token:
        return {"data": {}, "error": None}
    conn = _conn()
    try:
        real_token = token.replace("Bearer ", "")
        conn.execute("DELETE FROM ktv_sessions WHERE token = ?", [real_token])
        conn.commit()
        return {"data": {}, "error": None}
    finally:
        conn.close()


def _auth_get_session(token: str | None) -> dict:
    info = _validate_session(token)
    if not info:
        return {"data": None, "error": None}
    return {
        "data": {
            "user": {"id": info["user_id"], "display_name": info["display_name"]},
            "session": {"user_id": info["user_id"]},
        },
        "error": None,
    }


def _auth_send_otp(body: dict) -> dict:
    """Send OTP — course demo: auto-generate and include it in response.

    WorkBuddy SDK 期望 data 里有 verificationId 和 isExistingUser，
    前端 toast 会显示"验证码已发送"——但演示用必须让用户看到验证码。
    所以我们把 otp_code 也放进 data，前端专门加一行 toast 提示。
    """
    account = body.get("email") or body.get("phone") or body.get("account") or ""
    if not account:
        return _error("invalid_request", "account required")
    code = f"{random.randint(100000, 999999)}"
    expires = (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S")
    conn = _conn()
    try:
        conn.row_factory = None
        existing = conn.execute(
            "SELECT owner_id FROM ktv_user_profiles WHERE login_id = ?", [account]
        ).fetchone()
        is_existing = bool(existing)

        verification_id = _make_session_token()
        conn.execute(
            "INSERT OR REPLACE INTO ktv_otp_cache (account, code, purpose, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            [account, code, "register", _now_iso(), expires]
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "data": {
            "verificationId": verification_id,
            "isExistingUser": is_existing,
            # 课程演示用：验证码直接返回，前端 toast 会显示给用户
            "otp_code": code,
            "sent_to": account,
        },
        "error": None,
    }


def _auth_verify_otp(body: dict) -> dict:
    """Verify OTP and auto-register or sign in.

    前端传 payload = {verificationId, isExistingUser, token, password} + email/phone
    """
    account = body.get("email") or body.get("phone") or body.get("account") or ""
    code = str(body.get("token") or body.get("code") or "")
    if not account or not code:
        return _error("invalid_request", "account and code required")

    conn = _conn()
    try:
        conn.row_factory = None
        row = conn.execute(
            "SELECT code, expires_at FROM ktv_otp_cache WHERE account = ?", [account]
        ).fetchone()
        if not row or row[0] != code:
            return _error("invalid_otp", "invalid or expired OTP")
        if row[1] < _now_iso():
            return _error("invalid_otp", "OTP expired")

        conn.execute("DELETE FROM ktv_otp_cache WHERE account = ?", [account])

        existing = conn.execute(
            "SELECT owner_id, display_name FROM ktv_user_profiles WHERE login_id = ?", [account]
        ).fetchone()
        if existing:
            uid, name = existing[0], existing[1]
        else:
            uid = _make_id()
            name = account[:20]
            password = body.get("password") or ""
            conn.execute(
                "INSERT INTO ktv_user_profiles (owner_id, display_name, login_id, password_hash, updated_at) VALUES (?, ?, ?, ?, ?)",
                [uid, name, account, _hash_password(password) if password else None, _now_iso()]
            )
        conn.commit()
        token = _create_session(uid)
        return {
            "data": {
                "user": {"id": uid, "email": account, "display_name": name or account},
                "session": {"access_token": token, "user_id": uid},
            },
            "error": None,
        }
    finally:
        conn.close()


# ------------------------------------------------------------
# Convenience: set session on response headers
# ------------------------------------------------------------
def _extract_session_from_response(auth_resp: dict) -> str | None:
    """If auth response contains session token, return it."""
    data = auth_resp.get("data") or {}
    session = data.get("session") or {}
    return session.get("access_token") or None
