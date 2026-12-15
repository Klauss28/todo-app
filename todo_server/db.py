"""SQLite access with the standard library sqlite3 module (no ORM)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id            INTEGER PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label         TEXT NOT NULL,
    token_prefix  TEXT NOT NULL,              -- first chars, to recognise a token in listings
    token_hash    TEXT NOT NULL UNIQUE,       -- SHA-256 of the full token; the token itself is never stored
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    revoked_at    TEXT
);

CREATE TABLE IF NOT EXISTS lists (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    color       TEXT,                         -- '#rrggbb' chosen in the web UI (added in schema v2)
    icon        TEXT,                         -- optional emoji/icon (added in schema v2)
    version     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT                          -- soft delete (tombstone) so other devices can sync deletions
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lists_user_name ON lists(user_id, name) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_lists_user_updated ON lists(user_id, updated_at);

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    list_id     INTEGER REFERENCES lists(id),
    title       TEXT NOT NULL,
    notes       TEXT NOT NULL DEFAULT '',
    due_date    TEXT,                          -- ISO date YYYY-MM-DD
    priority    INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 4),
    done        INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    version     INTEGER NOT NULL DEFAULT 1,    -- optimistic concurrency
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT,
    completed_at TEXT                          -- when done was last set to true (added in schema v2)
);
CREATE INDEX IF NOT EXISTS ix_tasks_user_updated ON tasks(user_id, updated_at);
CREATE INDEX IF NOT EXISTS ix_tasks_user_list ON tasks(user_id, list_id);
CREATE INDEX IF NOT EXISTS ix_tasks_user_due ON tasks(user_id, due_date);

CREATE TABLE IF NOT EXISTS task_tags (
    task_id  INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    tag      TEXT NOT NULL,
    PRIMARY KEY (task_id, tag)
);
CREATE INDEX IF NOT EXISTS ix_task_tags_tag ON task_tags(tag);

-- Checklist items of a task (schema v2). Changes bump the parent task's version/updated_at,
-- so they travel with the task through updated_since and /sync.
CREATE TABLE IF NOT EXISTS subtasks (
    id          INTEGER PRIMARY KEY,
    task_id     INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    done        INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_subtasks_task ON subtasks(task_id, position);

-- OAuth 2.1 (schema v3). The server is its own authorization server: public clients only
-- (no client secrets), authorization code + PKCE S256, rotating refresh tokens.
-- Codes and tokens are random values; only their SHA-256 hashes are stored.
CREATE TABLE IF NOT EXISTS oauth_clients (
    id             INTEGER PRIMARY KEY,
    client_id      TEXT NOT NULL UNIQUE,
    client_name    TEXT NOT NULL,
    redirect_uris  TEXT NOT NULL,            -- JSON array
    created_at     TEXT NOT NULL,
    revoked_at     TEXT
);
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash       TEXT PRIMARY KEY,
    client_id       TEXT NOT NULL,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redirect_uri    TEXT NOT NULL,
    code_challenge  TEXT NOT NULL,
    scope           TEXT NOT NULL,
    resource        TEXT,
    family_id       TEXT NOT NULL,           -- tokens issued from this code share it
    expires_at      TEXT NOT NULL,
    used_at         TEXT
);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    id           INTEGER PRIMARY KEY,
    token_hash   TEXT NOT NULL UNIQUE,
    kind         TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
    family_id    TEXT NOT NULL,              -- one login; revoking the family logs that client out
    client_id    TEXT NOT NULL,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope        TEXT NOT NULL,
    resource     TEXT,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    used_at      TEXT,                       -- refresh tokens: set when rotated (reuse = theft signal)
    revoked_at   TEXT
);
CREATE INDEX IF NOT EXISTS ix_oauth_tokens_family ON oauth_tokens(family_id);
"""

SCHEMA_VERSION = 3

# Columns added after v1. Each is added with ALTER TABLE when missing, so an existing
# data/todo.db upgrades in place without losing rows. Additive only, never drops anything.
_ADDED_COLUMNS = [
    ("lists", "color", "TEXT"),
    ("lists", "icon", "TEXT"),
    ("tasks", "completed_at", "TEXT"),
    ("users", "password_hash", "TEXT"),  # v3: scrypt hash for the OAuth sign-in page; NULL = no password set
]


def utcnow() -> str:
    """UTC timestamp in a fixed-width ISO format, so string comparison == time comparison."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def to_utc_str(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        if db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Bring an older database up to SCHEMA_VERSION. Idempotent; returns what it changed."""
    done: list[str] = []
    for table, column, decl in _ADDED_COLUMNS:
        if column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")  # names are constants above
            done.append(f"{table}.{column}")
            if (table, column) == ("tasks", "completed_at"):
                # Best guess for tasks finished before the column existed: their last change.
                conn.execute("UPDATE tasks SET completed_at = updated_at WHERE done = 1 AND completed_at IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_tasks_user_completed ON tasks(user_id, completed_at)")
    if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return done
