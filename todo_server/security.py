"""API token creation and verification.

Tokens are 256-bit random values shown once. Only a SHA-256 hash is stored.
A fast hash is fine here (unlike passwords) because the input has full entropy
and cannot be brute-forced from the hash.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3

from .db import utcnow

TOKEN_PREFIX = "todo_"


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_or_create_user(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO users (name, created_at) VALUES (?, ?)", (name, utcnow()))
    return cur.lastrowid


def create_token(conn: sqlite3.Connection, user_name: str, label: str = "default") -> str:
    """Create a token for a user (creating the user if needed). Returns the plain token once."""
    user_id = get_or_create_user(conn, user_name)
    token = generate_token()
    conn.execute(
        "INSERT INTO api_tokens (user_id, label, token_prefix, token_hash, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (user_id, label, token[:9], hash_token(token), utcnow()),
    )
    conn.commit()
    return token


# ---------------------------------------------------------------- passwords (OAuth sign-in page)
# scrypt from the standard library: memory-hard, salted, parameters stored with the hash.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
                        maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, n, r, p, salt, want = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                            maxmem=64 * 1024 * 1024, dklen=len(want) // 2)
    except (ValueError, TypeError):
        return False
    return secrets.compare_digest(dk.hex(), want)


def set_password(conn: sqlite3.Connection, user_name: str, password: str) -> None:
    user_id = get_or_create_user(conn, user_name)
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
    conn.commit()


def lookup_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """Return (user_id, user_name, token_id) for a valid, non-revoked token."""
    row = conn.execute(
        "SELECT t.id AS token_id, u.id AS user_id, u.name AS user_name"
        " FROM api_tokens t JOIN users u ON u.id = t.user_id"
        " WHERE t.token_hash = ? AND t.revoked_at IS NULL",
        (hash_token(token),),
    ).fetchone()
    if row:
        conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (utcnow(), row["token_id"]))
        conn.commit()
    return row
