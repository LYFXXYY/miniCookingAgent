"""Minimal authentication for the demo deployment: password hashing plus signed tokens.

Stdlib only (PBKDF2-HMAC-SHA256 + HMAC) so the runtime keeps its current dependency
surface.  Tokens are stateless; the signing secret comes from ``AUTH_SECRET`` and
falls back to a generated file under ``data/`` so a restart does not log everyone out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PBKDF2_ITERATIONS = 240_000
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]{2,32}$")

# Burn this when the account is absent so a wrong username costs the same as a
# wrong password; otherwise the response time leaks which accounts exist.
_DUMMY_HASH = "pbkdf2_sha256$240000$00000000000000000000000000000000$0000000000000000000000000000000000000000000000000000000000000000"

_login_failures: dict[tuple[str, str], list[float]] = {}
LOGIN_MAX_FAILURES = int(os.getenv("AUTH_LOGIN_MAX_FAILURES", "5"))
LOGIN_WINDOW_SECONDS = int(os.getenv("AUTH_LOGIN_WINDOW_SECONDS", "60"))


class AuthError(Exception):
    """Authentication or registration failure carrying the HTTP status to return."""

    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


def _db_path() -> Path:
    from backend.chat_persistence import runtime_db_path

    return runtime_db_path()


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def init_auth_store() -> None:
    with _connect() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS app_users (
                 username TEXT PRIMARY KEY,
                 password_hash TEXT NOT NULL,
                 role TEXT NOT NULL DEFAULT 'user',
                 created_at TEXT NOT NULL
               )"""
        )


def _secret() -> bytes:
    configured = os.getenv("AUTH_SECRET", "").strip()
    if configured:
        return configured.encode("utf-8")
    secret_path = PROJECT_ROOT / "data" / "auth.secret"
    if secret_path.is_file():
        stored = secret_path.read_bytes().strip()
        if stored:
            return stored
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_bytes(32)
    secret_path.write_bytes(generated)
    try:
        secret_path.chmod(0o600)
    except OSError:
        pass
    return generated


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        expected = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(expected.hex(), digest_hex)


def _encode_segment(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _decode_segment(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(username: str, role: str) -> dict[str, Any]:
    ttl = max(60, int(os.getenv("AUTH_TOKEN_TTL_SECONDS", "43200")))
    expires_at = int(time.time()) + ttl
    payload = {"u": username, "r": role, "exp": expires_at, "jti": secrets.token_hex(8)}
    body = _encode_segment(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _encode_segment(
        hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest()
    )
    return {"access_token": f"{body}.{signature}", "expires_at": expires_at}


def decode_token(token: str) -> dict[str, Any]:
    body, separator, signature = (token or "").partition(".")
    if not separator or not body or not signature:
        raise AuthError("登录凭证无效，请重新登录")
    expected = _encode_segment(
        hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, signature):
        raise AuthError("登录凭证无效，请重新登录")
    try:
        payload = json.loads(_decode_segment(body))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AuthError("登录凭证无效，请重新登录") from exc
    if not isinstance(payload, dict) or not str(payload.get("u") or ""):
        raise AuthError("登录凭证无效，请重新登录")
    if int(payload.get("exp") or 0) <= int(time.time()):
        raise AuthError("登录已过期，请重新登录")
    return {"username": str(payload["u"]), "role": str(payload.get("r") or "user")}


def _validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
        raise AuthError(
            f"密码长度需在 {MIN_PASSWORD_LENGTH} 到 {MAX_PASSWORD_LENGTH} 个字符之间", 422
        )


def _throttle_key(username: str, client_host: str) -> tuple[str, str]:
    return (username.lower(), client_host or "unknown")


def _check_throttle(key: tuple[str, str]) -> None:
    now = time.time()
    cutoff = now - LOGIN_WINDOW_SECONDS
    attempts = [item for item in _login_failures.get(key, []) if item > cutoff]
    if len(attempts) >= LOGIN_MAX_FAILURES:
        _login_failures[key] = attempts
        raise AuthError("失败次数过多，请稍后再试", 429)
    _login_failures[key] = attempts


def _record_failure(key: tuple[str, str]) -> None:
    _login_failures.setdefault(key, []).append(time.time())


def _clear_failures(key: tuple[str, str]) -> None:
    _login_failures.pop(key, None)


def _resolve_role(requested: str | None, admin_code: str | None) -> str:
    role = (requested or "user").strip().lower()
    if role != "admin":
        return "user"
    expected = os.getenv("AUTH_ADMIN_CODE", "").strip()
    if not expected or not hmac.compare_digest(expected, (admin_code or "").strip()):
        raise AuthError("管理员邀请码无效", 403)
    return "admin"


def register_user(
    username: str,
    password: str,
    *,
    role: str | None = "user",
    admin_code: str | None = None,
) -> dict[str, Any]:
    name = (username or "").strip()
    if not USERNAME_PATTERN.fullmatch(name):
        raise AuthError("用户名需为 2-32 个中英文、数字、点、下划线或短横线", 422)
    _validate_password(password or "")
    resolved_role = _resolve_role(role, admin_code)

    max_users = max(1, int(os.getenv("AUTH_MAX_USERS", "50")))
    init_auth_store()
    with _connect() as connection:
        current = connection.execute("SELECT COUNT(*) AS n FROM app_users").fetchone()["n"]
        if current >= max_users:
            raise AuthError("注册用户数已达上限，请联系管理员", 403)
        try:
            connection.execute(
                "INSERT INTO app_users (username, password_hash, role, created_at) "
                "VALUES (?, ?, ?, ?)",
                (name, hash_password(password), resolved_role, datetime.now().isoformat()),
            )
        except sqlite3.IntegrityError as exc:
            raise AuthError("用户名已存在", 409) from exc
    return {"username": name, "role": resolved_role}


def authenticate(
    username: str,
    password: str,
    *,
    client_host: str = "",
) -> dict[str, Any]:
    name = (username or "").strip()
    key = _throttle_key(name, client_host)
    _check_throttle(key)
    init_auth_store()
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM app_users WHERE username = ?", (name,)
        ).fetchone()
    if row is None:
        verify_password(password or "", _DUMMY_HASH)
        _record_failure(key)
        raise AuthError("用户名或密码错误")
    if not verify_password(password or "", row["password_hash"]):
        _record_failure(key)
        raise AuthError("用户名或密码错误")
    _clear_failures(key)
    return {"username": row["username"], "role": row["role"] or "user"}


def user_count() -> int:
    init_auth_store()
    with _connect() as connection:
        return int(connection.execute("SELECT COUNT(*) AS n FROM app_users").fetchone()["n"])


def reset_login_throttle() -> None:
    """Test helper: forget recorded failures."""
    _login_failures.clear()


__all__ = [
    "AuthError",
    "authenticate",
    "decode_token",
    "hash_password",
    "init_auth_store",
    "issue_token",
    "register_user",
    "reset_login_throttle",
    "user_count",
    "verify_password",
]
