"""FastAPI application: REST API under /api/v1, web page at /, health at /health."""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Iterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import __version__
from .config import get_settings
from .db import connect, init_db, to_utc_str, utcnow
from .models import (
    Health, ListCreate, ListOut, ListUpdate, Me, SubtaskCreate, SubtaskOut, SubtaskUpdate, SyncOut,
    TaskCreate, TaskOut, TaskUpdate,
)
from .oauth import ACCESS_PREFIX, SCOPES, build_router as build_oauth_router, lookup_access_token
from .security import lookup_token

STATIC_DIR = Path(__file__).parent / "static"
# Only these files are served under /static/ (the folder also holds backups that must not be exposed).
STATIC_FILES = {
    "app.js": "text/javascript",
    "app.css": "text/css",
    "manifest.webmanifest": "application/manifest+json",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "apple-touch-icon.png": "image/png",
}
bearer = HTTPBearer(auto_error=False, description="Per-user API token: `Authorization: Bearer todo_...`")


class User:
    def __init__(self, user_id: int, name: str, token_id: int, scopes: frozenset[str] = frozenset(SCOPES),
                 via: str = "api_token"):
        self.id, self.name, self.token_id, self.scopes, self.via = user_id, name, token_id, scopes, via


# ---------------------------------------------------------------- dependencies

def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    conn = connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


DB = Annotated[sqlite3.Connection, Depends(get_db)]


def _challenge(request: Request, error: str | None = None, scope: str | None = None) -> dict[str, str]:
    """WWW-Authenticate header pointing clients to the protected-resource metadata (RFC 9728)."""
    parts = [f'resource_metadata="{request.app.state.public_url}/.well-known/oauth-protected-resource"']
    if error:
        parts.append(f'error="{error}"')
    if scope:
        parts.append(f'scope="{scope}"')
    return {"WWW-Authenticate": "Bearer " + ", ".join(parts)}


def current_user(request: Request, db: DB,
                 creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> User:
    """Accepts either a classic API token (todo_..., full access) or an OAuth access token (tdo_at_..., scoped).
    Reading needs todo:read, anything that changes data needs todo:write."""
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token", headers=_challenge(request))
    token = creds.credentials
    if token.startswith(ACCESS_PREFIX):
        row = lookup_access_token(db, token)
        if row is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid, expired or revoked access token",
                                headers=_challenge(request, "invalid_token"))
        user = User(row["user_id"], row["user_name"], row["token_id"], frozenset(row["scope"].split()), "oauth")
    else:
        row = lookup_token(db, token)
        if row is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or revoked token",
                                headers=_challenge(request, "invalid_token"))
        user = User(row["user_id"], row["user_name"], row["token_id"])
    needed = "todo:read" if request.method in ("GET", "HEAD", "OPTIONS") else "todo:write"
    if needed not in user.scopes:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"This token lacks the {needed} scope",
                            headers=_challenge(request, "insufficient_scope", needed))
    return user


CurrentUser = Annotated[User, Depends(current_user)]


# ---------------------------------------------------------------- row helpers

def _task_out(db: sqlite3.Connection, row: sqlite3.Row) -> TaskOut:
    tags = [r["tag"] for r in db.execute("SELECT tag FROM task_tags WHERE task_id = ? ORDER BY tag", (row["id"],))]
    subs = [SubtaskOut(id=r["id"], title=r["title"], done=bool(r["done"]), position=r["position"])
            for r in db.execute("SELECT * FROM subtasks WHERE task_id = ? ORDER BY position, id", (row["id"],))]
    return TaskOut(
        id=row["id"], list_id=row["list_id"], title=row["title"], notes=row["notes"],
        due_date=row["due_date"], priority=row["priority"], tags=tags, done=bool(row["done"]),
        version=row["version"], created_at=row["created_at"], updated_at=row["updated_at"],
        deleted_at=row["deleted_at"], completed_at=row["completed_at"], subtasks=subs,
    )


def _list_out(db: sqlite3.Connection, row: sqlite3.Row) -> ListOut:
    n = db.execute("SELECT COUNT(*) FROM tasks WHERE list_id = ? AND done = 0 AND deleted_at IS NULL",
                   (row["id"],)).fetchone()[0]
    return ListOut(id=row["id"], name=row["name"], version=row["version"], created_at=row["created_at"],
                   updated_at=row["updated_at"], deleted_at=row["deleted_at"], open_tasks=n,
                   color=row["color"], icon=row["icon"])


def _get_task_row(db: sqlite3.Connection, user: User, task_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                     (task_id, user.id)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return row


def _touch_task(db: sqlite3.Connection, task_id: int) -> None:
    """Bump a task's version and updated_at after a change to its subtasks (so sync sees it)."""
    db.execute("UPDATE tasks SET version = version + 1, updated_at = ? WHERE id = ?", (utcnow(), task_id))


def _get_subtask_row(db: sqlite3.Connection, task_id: int, sub_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM subtasks WHERE id = ? AND task_id = ?", (sub_id, task_id)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Subtask not found")
    return row


def _get_list_row(db: sqlite3.Connection, user: User, list_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM lists WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                     (list_id, user.id)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "List not found")
    return row


def _check_list_id(db: sqlite3.Connection, user: User, list_id: int | None) -> None:
    if list_id is not None:
        _get_list_row(db, user, list_id)


def _conflict(current: TaskOut | ListOut) -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT,
        detail={"message": "Version conflict: the item was changed on another device. "
                           "Re-fetch it and retry.", "current": current.model_dump()},
    )


def _set_tags(db: sqlite3.Connection, task_id: int, tags: list[str]) -> None:
    db.execute("DELETE FROM task_tags WHERE task_id = ?", (task_id,))
    db.executemany("INSERT INTO task_tags (task_id, tag) VALUES (?, ?)", [(task_id, t) for t in tags])


# ---------------------------------------------------------------- app

def create_app(db_path: str | None = None, public_url: str | None = None, with_mcp: bool = True) -> FastAPI:
    settings = get_settings()
    db_path = db_path or settings.db_path
    public_url = (public_url or settings.public_url).rstrip("/")
    mcp_sessions = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db(app.state.db_path)
        if mcp_sessions is None:
            yield
        else:
            async with mcp_sessions.run():  # the remote MCP endpoint's session manager
                yield

    app = FastAPI(
        title="Todo API",
        version=__version__,
        description="Personal multi-device to-do service. Server is the single source of truth; "
                    "clients sync with `updated_since` / `/sync` and use `version` for optimistic concurrency.",
        lifespan=lifespan,
    )
    app.state.db_path = db_path
    app.state.public_url = public_url
    app.include_router(build_oauth_router())

    # ---------- public

    @app.get("/health", response_model=Health, tags=["ops"])
    def health(db: DB) -> Health:
        db.execute("SELECT 1").fetchone()
        return Health(status="ok", version=__version__, database="ok")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        # Served from the root so its scope covers the whole app (PWA: installable, opens offline).
        return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    def apple_touch_icon() -> FileResponse:
        # iOS also looks for this file at the root.
        return FileResponse(STATIC_DIR / "apple-touch-icon.png", media_type="image/png")

    @app.get("/static/{filename}", include_in_schema=False)
    def static_file(filename: str) -> FileResponse:
        if filename not in STATIC_FILES:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        return FileResponse(STATIC_DIR / filename, media_type=STATIC_FILES[filename],
                            headers={"Cache-Control": "no-cache"})

    # ---------- auth

    @app.get("/api/v1/me", response_model=Me, tags=["auth"])
    def me(user: CurrentUser) -> Me:
        return Me(user=user.name, token_id=user.token_id)

    # ---------- lists

    @app.get("/api/v1/lists", response_model=list[ListOut], tags=["lists"])
    def get_lists(db: DB, user: CurrentUser) -> list[ListOut]:
        rows = db.execute("SELECT * FROM lists WHERE user_id = ? AND deleted_at IS NULL ORDER BY name",
                          (user.id,)).fetchall()
        return [_list_out(db, r) for r in rows]

    @app.post("/api/v1/lists", response_model=ListOut, status_code=201, tags=["lists"])
    def create_list(body: ListCreate, db: DB, user: CurrentUser) -> ListOut:
        now = utcnow()
        try:
            cur = db.execute("INSERT INTO lists (user_id, name, color, icon, created_at, updated_at)"
                             " VALUES (?, ?, ?, ?, ?, ?)",
                             (user.id, body.name.strip(), body.color, body.icon, now, now))
        except sqlite3.IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, "A list with that name already exists")
        db.commit()
        return _list_out(db, _get_list_row(db, user, cur.lastrowid))

    @app.get("/api/v1/lists/{list_id}", response_model=ListOut, tags=["lists"])
    def get_list(list_id: int, db: DB, user: CurrentUser) -> ListOut:
        return _list_out(db, _get_list_row(db, user, list_id))

    @app.patch("/api/v1/lists/{list_id}", response_model=ListOut, tags=["lists"])
    def update_list(list_id: int, body: ListUpdate, db: DB, user: CurrentUser) -> ListOut:
        row = _get_list_row(db, user, list_id)
        if body.version != row["version"]:
            raise _conflict(_list_out(db, row))
        changes = body.model_dump(exclude_unset=True, exclude={"version"})
        if "name" in changes:
            if changes["name"] is None:
                raise HTTPException(422, "name cannot be null")
            changes["name"] = changes["name"].strip()
        sets = [f"{col} = ?" for col in changes]  # column names come from the model, not user input
        try:
            cur = db.execute(
                f"UPDATE lists SET {', '.join(sets + ['version = version + 1', 'updated_at = ?'])}"
                " WHERE id = ? AND version = ?", [*changes.values(), utcnow(), list_id, body.version])
        except sqlite3.IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, "A list with that name already exists")
        if cur.rowcount == 0:  # lost a race between read and write
            raise _conflict(_list_out(db, _get_list_row(db, user, list_id)))
        db.commit()
        return _list_out(db, _get_list_row(db, user, list_id))

    @app.delete("/api/v1/lists/{list_id}", status_code=204, tags=["lists"])
    def delete_list(list_id: int, db: DB, user: CurrentUser,
                    version: int | None = Query(None, description="Optional: only delete if still at this version")) -> Response:
        """Soft-deletes the list; its tasks are kept and moved to 'no list'."""
        row = _get_list_row(db, user, list_id)
        if version is not None and version != row["version"]:
            raise _conflict(_list_out(db, row))
        now = utcnow()
        db.execute("UPDATE tasks SET list_id = NULL, version = version + 1, updated_at = ?"
                   " WHERE list_id = ? AND user_id = ?", (now, list_id, user.id))
        db.execute("UPDATE lists SET deleted_at = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                   (now, now, list_id))
        db.commit()
        return Response(status_code=204)

    # ---------- tasks

    @app.get("/api/v1/tasks", response_model=list[TaskOut], tags=["tasks"])
    def get_tasks(
        db: DB, user: CurrentUser,
        list_id: int | None = Query(None, description="Only tasks in this list"),
        no_list: bool = Query(False, description="Only tasks without a list"),
        done: bool | None = Query(None, description="Filter by done flag"),
        tag: str | None = Query(None, description="Only tasks with this tag"),
        due_before: date | None = Query(None, description="Due on or before this date"),
        due_after: date | None = Query(None, description="Due on or after this date"),
        q: str | None = Query(None, description="Search in title and notes (case-insensitive)"),
        updated_since: datetime | None = Query(None, description="Only items changed after this time "
                                               "(ISO 8601). Includes deleted items (tombstones)."),
        limit: int = Query(200, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ) -> list[TaskOut]:
        sql = ["SELECT * FROM tasks WHERE user_id = ?"]
        args: list = [user.id]
        if updated_since is not None:
            sql.append("AND updated_at > ?")
            args.append(to_utc_str(updated_since))
        else:
            sql.append("AND deleted_at IS NULL")
        if list_id is not None:
            sql.append("AND list_id = ?")
            args.append(list_id)
        if no_list:
            sql.append("AND list_id IS NULL")
        if done is not None:
            sql.append("AND done = ?")
            args.append(int(done))
        if tag:
            sql.append("AND id IN (SELECT task_id FROM task_tags WHERE tag = ?)")
            args.append(tag.strip().lower())
        if due_before:
            sql.append("AND due_date <= ?")
            args.append(due_before.isoformat())
        if due_after:
            sql.append("AND due_date >= ?")
            args.append(due_after.isoformat())
        if q:
            sql.append("AND (title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')")
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [pattern, pattern]
        sql.append("ORDER BY done, due_date IS NULL, due_date, priority, id LIMIT ? OFFSET ?")
        args += [limit, offset]
        return [_task_out(db, r) for r in db.execute(" ".join(sql), args).fetchall()]

    @app.post("/api/v1/tasks", response_model=TaskOut, status_code=201, tags=["tasks"])
    def create_task(body: TaskCreate, db: DB, user: CurrentUser) -> TaskOut:
        _check_list_id(db, user, body.list_id)
        now = utcnow()
        cur = db.execute(
            "INSERT INTO tasks (user_id, list_id, title, notes, due_date, priority, done, completed_at,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user.id, body.list_id, body.title.strip(), body.notes,
             body.due_date.isoformat() if body.due_date else None, body.priority, int(body.done),
             now if body.done else None, now, now))
        _set_tags(db, cur.lastrowid, body.tags)
        db.commit()
        return _task_out(db, _get_task_row(db, user, cur.lastrowid))

    @app.get("/api/v1/tasks/{task_id}", response_model=TaskOut, tags=["tasks"])
    def get_task(task_id: int, db: DB, user: CurrentUser) -> TaskOut:
        return _task_out(db, _get_task_row(db, user, task_id))

    @app.patch("/api/v1/tasks/{task_id}", response_model=TaskOut, tags=["tasks"],
               responses={409: {"description": "Stale version; body contains the current task"}})
    def update_task(task_id: int, body: TaskUpdate, db: DB, user: CurrentUser) -> TaskOut:
        row = _get_task_row(db, user, task_id)
        if body.version != row["version"]:
            raise _conflict(_task_out(db, row))
        now = utcnow()
        changes = body.model_dump(exclude_unset=True, exclude={"version", "tags"})
        if "list_id" in changes:
            _check_list_id(db, user, changes["list_id"])
        if "due_date" in changes and changes["due_date"] is not None:
            changes["due_date"] = changes["due_date"].isoformat()
        if "done" in changes:
            if changes["done"] is None:
                raise HTTPException(422, "done cannot be null")
            changes["done"] = int(changes["done"])
            if changes["done"] != row["done"]:  # record when it was finished; clear on re-open
                changes["completed_at"] = now if changes["done"] else None
        if "title" in changes:
            if changes["title"] is None:
                raise HTTPException(422, "title cannot be null")
            changes["title"] = changes["title"].strip()
        for k in ("priority", "notes"):
            if k in changes and changes[k] is None:
                raise HTTPException(422, f"{k} cannot be null")
        sets = [f"{col} = ?" for col in changes]  # column names come from the model, not user input
        cur = db.execute(
            f"UPDATE tasks SET {', '.join(sets + ['version = version + 1', 'updated_at = ?'])}"
            " WHERE id = ? AND user_id = ? AND version = ?",
            [*changes.values(), now, task_id, user.id, body.version])
        if cur.rowcount == 0:  # concurrent writer won between our read and write
            db.rollback()
            raise _conflict(_task_out(db, _get_task_row(db, user, task_id)))
        if body.tags is not None:
            _set_tags(db, task_id, body.tags)
        db.commit()
        return _task_out(db, _get_task_row(db, user, task_id))

    @app.delete("/api/v1/tasks/{task_id}", status_code=204, tags=["tasks"])
    def delete_task(task_id: int, db: DB, user: CurrentUser,
                    version: int | None = Query(None, description="Optional: only delete if still at this version")) -> Response:
        row = _get_task_row(db, user, task_id)
        if version is not None and version != row["version"]:
            raise _conflict(_task_out(db, row))
        now = utcnow()
        db.execute("UPDATE tasks SET deleted_at = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                   (now, now, task_id))
        db.commit()
        return Response(status_code=204)

    @app.post("/api/v1/tasks/{task_id}/restore", response_model=TaskOut, tags=["tasks"])
    def restore_task(task_id: int, db: DB, user: CurrentUser) -> TaskOut:
        """Undo a delete: clears `deleted_at` (the web UI's undo toast uses this).

        If the task's list was deleted meanwhile, the task comes back without a list."""
        row = db.execute("SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user.id)).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
        if row["deleted_at"] is not None:
            list_ok = row["list_id"] is None or db.execute(
                "SELECT 1 FROM lists WHERE id = ? AND deleted_at IS NULL", (row["list_id"],)).fetchone()
            db.execute("UPDATE tasks SET deleted_at = NULL, list_id = ?, version = version + 1, updated_at = ?"
                       " WHERE id = ?", (row["list_id"] if list_ok else None, utcnow(), task_id))
            db.commit()
        return _task_out(db, _get_task_row(db, user, task_id))

    # ---------- subtasks (checklist items). Each change bumps the parent task's version.

    @app.post("/api/v1/tasks/{task_id}/subtasks", response_model=TaskOut, status_code=201, tags=["subtasks"])
    def add_subtask(task_id: int, body: SubtaskCreate, db: DB, user: CurrentUser) -> TaskOut:
        """Appends a checklist item and returns the whole updated task."""
        _get_task_row(db, user, task_id)
        now = utcnow()
        pos = db.execute("SELECT COALESCE(MAX(position) + 1, 0) FROM subtasks WHERE task_id = ?",
                         (task_id,)).fetchone()[0]
        db.execute("INSERT INTO subtasks (task_id, title, done, position, created_at, updated_at)"
                   " VALUES (?, ?, ?, ?, ?, ?)", (task_id, body.title.strip(), int(body.done), pos, now, now))
        _touch_task(db, task_id)
        db.commit()
        return _task_out(db, _get_task_row(db, user, task_id))

    @app.patch("/api/v1/tasks/{task_id}/subtasks/{sub_id}", response_model=TaskOut, tags=["subtasks"])
    def update_subtask(task_id: int, sub_id: int, body: SubtaskUpdate, db: DB, user: CurrentUser) -> TaskOut:
        _get_task_row(db, user, task_id)
        _get_subtask_row(db, task_id, sub_id)
        changes = body.model_dump(exclude_unset=True)
        for k, v in changes.items():
            if v is None:
                raise HTTPException(422, f"{k} cannot be null")
        if "title" in changes:
            changes["title"] = changes["title"].strip()
        if "done" in changes:
            changes["done"] = int(changes["done"])
        if changes:
            sets = [f"{col} = ?" for col in changes]  # column names come from the model
            db.execute(f"UPDATE subtasks SET {', '.join(sets + ['updated_at = ?'])} WHERE id = ?",
                       [*changes.values(), utcnow(), sub_id])
            _touch_task(db, task_id)
            db.commit()
        return _task_out(db, _get_task_row(db, user, task_id))

    @app.delete("/api/v1/tasks/{task_id}/subtasks/{sub_id}", response_model=TaskOut, tags=["subtasks"])
    def delete_subtask(task_id: int, sub_id: int, db: DB, user: CurrentUser) -> TaskOut:
        _get_task_row(db, user, task_id)
        _get_subtask_row(db, task_id, sub_id)
        db.execute("DELETE FROM subtasks WHERE id = ?", (sub_id,))
        _touch_task(db, task_id)
        db.commit()
        return _task_out(db, _get_task_row(db, user, task_id))

    # ---------- sync

    @app.get("/api/v1/sync", response_model=SyncOut, tags=["sync"])
    def sync(db: DB, user: CurrentUser,
             since: datetime | None = Query(None, description="server_time from your previous sync; "
                                            "omit for a full snapshot")) -> SyncOut:
        """Everything that changed since `since`, including deletions (rows with `deleted_at`)."""
        server_time = utcnow()  # taken before reading, so nothing committed later is skipped next time
        if since is None:
            lrows = db.execute("SELECT * FROM lists WHERE user_id = ? AND deleted_at IS NULL", (user.id,))
            trows = db.execute("SELECT * FROM tasks WHERE user_id = ? AND deleted_at IS NULL", (user.id,))
        else:
            s = to_utc_str(since)
            lrows = db.execute("SELECT * FROM lists WHERE user_id = ? AND updated_at > ?", (user.id, s))
            trows = db.execute("SELECT * FROM tasks WHERE user_id = ? AND updated_at > ?", (user.id, s))
        return SyncOut(server_time=server_time,
                       lists=[_list_out(db, r) for r in lrows.fetchall()],
                       tasks=[_task_out(db, r) for r in trows.fetchall()])

    # ---------- remote MCP at /mcp (needs the optional `mcp` package; mounted last)
    if with_mcp:
        try:
            from .mcp_remote import mount_mcp
        except ImportError:  # pragma: no cover - mcp not installed: the app works without it
            pass
        else:
            mcp_sessions = mount_mcp(app, public_url)

    return app


app = create_app()
