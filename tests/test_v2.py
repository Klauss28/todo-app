"""Schema v2: project colour/icon, partial list updates, completed_at, subtasks, restore,
static app files and the in-place migration of a v1 database."""

import sqlite3
import time

from todo_server.db import connect, init_db, migrate


# ---------------------------------------------------------------- projects (lists)

def test_list_color_and_icon(client):
    r = client.post("/api/v1/lists", json={"name": "Music", "color": "#FF4FD8", "icon": "🎧"})
    assert r.status_code == 201
    lst = r.json()
    assert lst["color"] == "#FF4FD8" and lst["icon"] == "🎧"
    assert client.get("/api/v1/lists").json()[0]["color"] == "#FF4FD8"
    # optional: plain lists still work and have no colour
    plain = client.post("/api/v1/lists", json={"name": "Plain"}).json()
    assert plain["color"] is None and plain["icon"] is None


def test_list_color_validation(client):
    assert client.post("/api/v1/lists", json={"name": "x", "color": "red"}).status_code == 422
    assert client.post("/api/v1/lists", json={"name": "x", "color": "#12345"}).status_code == 422
    assert client.post("/api/v1/lists", json={"name": "x", "icon": "way too long icon"}).status_code == 422
    # a blank icon is stored as "no icon"
    assert client.post("/api/v1/lists", json={"name": "y", "icon": "  "}).json()["icon"] is None


def test_list_partial_update(client):
    lst = client.post("/api/v1/lists", json={"name": "Work", "color": "#00e5ff", "icon": "💼"}).json()
    r = client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 1, "color": "#b388ff"})
    assert r.status_code == 200
    u = r.json()
    assert u["name"] == "Work" and u["color"] == "#b388ff" and u["icon"] == "💼" and u["version"] == 2
    u = client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 2, "name": " Job ", "icon": None}).json()
    assert u["name"] == "Job" and u["icon"] is None and u["color"] == "#b388ff" and u["version"] == 3
    assert client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 3, "name": None}).status_code == 422
    assert client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 3, "color": "nope"}).status_code == 422
    assert client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 1, "color": "#000000"}).status_code == 409
    other = client.post("/api/v1/lists", json={"name": "Other"}).json()
    assert client.patch(f"/api/v1/lists/{other['id']}", json={"version": 1, "name": "Job"}).status_code == 409


def test_delete_project_keeps_tasks_in_inbox(client):
    lst = client.post("/api/v1/lists", json={"name": "Temp", "color": "#ff9e80"}).json()
    t = client.post("/api/v1/tasks", json={"title": "keep me", "list_id": lst["id"]}).json()
    assert client.delete(f"/api/v1/lists/{lst['id']}").status_code == 204
    after = client.get(f"/api/v1/tasks/{t['id']}").json()
    assert after["list_id"] is None and after["version"] == 2
    assert [x["id"] for x in client.get("/api/v1/tasks", params={"no_list": True}).json()] == [t["id"]]


# ---------------------------------------------------------------- completed_at

def test_completed_at_set_and_cleared(client):
    t = client.post("/api/v1/tasks", json={"title": "x"}).json()
    assert t["completed_at"] is None
    done = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "done": True}).json()
    assert done["completed_at"] is not None and done["completed_at"] == done["updated_at"]
    # editing something else keeps the original completion time
    edited = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 2, "title": "y", "done": True}).json()
    assert edited["completed_at"] == done["completed_at"]
    reopened = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 3, "done": False}).json()
    assert reopened["completed_at"] is None
    assert client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 4, "done": None}).status_code == 422


def test_completed_at_on_create_done(client):
    t = client.post("/api/v1/tasks", json={"title": "already", "done": True}).json()
    assert t["done"] is True and t["completed_at"] == t["created_at"]


def test_priority_still_defaults_to_3(client):
    assert client.post("/api/v1/tasks", json={"title": "no prio"}).json()["priority"] == 3


# ---------------------------------------------------------------- subtasks

def test_subtasks_crud(client):
    t = client.post("/api/v1/tasks", json={"title": "Pack"}).json()
    assert t["subtasks"] == []
    r = client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": " Passport "})
    assert r.status_code == 201
    t2 = r.json()
    assert [s["title"] for s in t2["subtasks"]] == ["Passport"]
    assert t2["version"] == 2  # parent version bumps so other devices and 409 checks see it
    t3 = client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": "Charger"}).json()
    a, b = t3["subtasks"]
    assert (a["position"], b["position"]) == (0, 1) and a["done"] is False

    t4 = client.patch(f"/api/v1/tasks/{t['id']}/subtasks/{b['id']}", json={"done": True}).json()
    assert t4["subtasks"][1]["done"] is True and t4["version"] == 4
    t5 = client.patch(f"/api/v1/tasks/{t['id']}/subtasks/{a['id']}", json={"title": "Passport + visa"}).json()
    assert t5["subtasks"][0]["title"] == "Passport + visa"

    t6 = client.delete(f"/api/v1/tasks/{t['id']}/subtasks/{a['id']}").json()
    assert [s["id"] for s in t6["subtasks"]] == [b["id"]]
    assert client.get(f"/api/v1/tasks/{t['id']}").json()["subtasks"] == t6["subtasks"]


def test_subtask_validation_and_not_found(client):
    t = client.post("/api/v1/tasks", json={"title": "x"}).json()
    other = client.post("/api/v1/tasks", json={"title": "y"}).json()
    assert client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": ""}).status_code == 422
    assert client.post("/api/v1/tasks/999/subtasks", json={"title": "a"}).status_code == 404
    s = client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": "a"}).json()["subtasks"][0]
    # a subtask id only works under its own task
    assert client.patch(f"/api/v1/tasks/{other['id']}/subtasks/{s['id']}", json={"done": True}).status_code == 404
    assert client.delete(f"/api/v1/tasks/{other['id']}/subtasks/{s['id']}").status_code == 404
    assert client.patch(f"/api/v1/tasks/{t['id']}/subtasks/{s['id']}", json={"title": None}).status_code == 422


def test_subtasks_are_isolated_between_users(client, other_client):
    t = client.post("/api/v1/tasks", json={"title": "mine"}).json()
    s = client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": "a"}).json()["subtasks"][0]
    assert other_client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": "b"}).status_code == 404
    assert other_client.patch(f"/api/v1/tasks/{t['id']}/subtasks/{s['id']}", json={"done": True}).status_code == 404
    assert other_client.delete(f"/api/v1/tasks/{t['id']}/subtasks/{s['id']}").status_code == 404


def test_subtask_change_shows_up_in_sync(client):
    t = client.post("/api/v1/tasks", json={"title": "x"}).json()
    time.sleep(0.01)
    since = client.get("/api/v1/sync").json()["server_time"]
    time.sleep(0.01)
    client.post(f"/api/v1/tasks/{t['id']}/subtasks", json={"title": "step"})
    delta = client.get("/api/v1/sync", params={"since": since}).json()
    assert [x["id"] for x in delta["tasks"]] == [t["id"]]
    assert delta["tasks"][0]["subtasks"][0]["title"] == "step"


# ---------------------------------------------------------------- restore (undo delete)

def test_restore_deleted_task(client, other_client):
    lst = client.post("/api/v1/lists", json={"name": "L"}).json()
    t = client.post("/api/v1/tasks", json={"title": "oops", "list_id": lst["id"], "tags": ["a"]}).json()
    client.delete(f"/api/v1/tasks/{t['id']}")
    assert other_client.post(f"/api/v1/tasks/{t['id']}/restore").status_code == 404
    r = client.post(f"/api/v1/tasks/{t['id']}/restore")
    assert r.status_code == 200
    back = r.json()
    assert back["deleted_at"] is None and back["list_id"] == lst["id"] and back["tags"] == ["a"]
    assert back["version"] == 3
    # restoring a live task is a no-op
    assert client.post(f"/api/v1/tasks/{t['id']}/restore").json()["version"] == 3
    assert client.post("/api/v1/tasks/999/restore").status_code == 404


def test_restore_after_list_deleted_goes_to_inbox(client):
    lst = client.post("/api/v1/lists", json={"name": "Gone"}).json()
    t = client.post("/api/v1/tasks", json={"title": "x", "list_id": lst["id"]}).json()
    client.delete(f"/api/v1/tasks/{t['id']}")
    client.delete(f"/api/v1/lists/{lst['id']}")
    assert client.post(f"/api/v1/tasks/{t['id']}/restore").json()["list_id"] is None


# ---------------------------------------------------------------- static web app

def test_static_app_files(anon):
    html = anon.get("/").text
    assert "<title>Todo</title>" in html and "/static/app.js" in html and "/static/app.css" in html
    js = anon.get("/static/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    css = anon.get("/static/app.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    # only whitelisted files: backups and the rest of the folder are not served
    assert anon.get("/static/index.html.bak-2026-12-09").status_code == 404
    assert anon.get("/static/index.html").status_code == 404
    assert anon.get("/static/..%2Fmain.py").status_code == 404


def test_web_page_has_no_priority_and_no_external_assets(anon):
    page = anon.get("/").text + anon.get("/static/app.js").text + anon.get("/static/app.css").text
    assert "priority" not in page.lower()
    for bad in ("http://", "https://", "@import", "url(http"):
        assert bad not in page


# ---------------------------------------------------------------- migration

V1_SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
CREATE TABLE api_tokens (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT NOT NULL, token_prefix TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
    last_used_at TEXT, revoked_at TEXT);
CREATE TABLE lists (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    deleted_at TEXT);
CREATE TABLE tasks (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    list_id INTEGER REFERENCES lists(id), title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', due_date TEXT,
    priority INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 4),
    done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)), version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE task_tags (task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, tag TEXT NOT NULL,
    PRIMARY KEY (task_id, tag));
INSERT INTO users VALUES (1, 'klaus', '2026-01-01T00:00:00.000000Z');
INSERT INTO lists (id, user_id, name, created_at, updated_at) VALUES (1, 1, 'Job', 'T0', 'T0');
INSERT INTO tasks (id, user_id, list_id, title, priority, done, created_at, updated_at)
    VALUES (1, 1, 1, 'open one', 2, 0, 'T0', 'T1'), (2, 1, NULL, 'finished', 3, 1, 'T0', 'T2');
INSERT INTO task_tags VALUES (1, 'career');
"""


def _cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_migration_upgrades_v1_database_in_place(tmp_path):
    path = str(tmp_path / "old.db")
    raw = sqlite3.connect(path)
    raw.executescript(V1_SCHEMA)
    raw.commit()
    raw.close()

    init_db(path)  # what the server does at startup
    conn = connect(path)
    try:
        assert {"color", "icon"} <= _cols(conn, "lists")
        assert "completed_at" in _cols(conn, "tasks")
        assert "subtasks" in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3  # v3 = OAuth tables + users.password_hash
        assert "password_hash" in _cols(conn, "users")
        assert {"oauth_clients", "oauth_codes", "oauth_tokens"} <= \
            {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM tasks")}
        assert rows[1]["title"] == "open one" and rows[1]["priority"] == 2 and rows[1]["completed_at"] is None
        assert rows[2]["completed_at"] == "T2"  # backfilled from updated_at for already-done tasks
        assert rows[1]["version"] == 1 and rows[1]["updated_at"] == "T1"  # data untouched
        assert conn.execute("SELECT tag FROM task_tags").fetchone()[0] == "career"
        assert conn.execute("SELECT name, color FROM lists").fetchone()[:] == ("Job", None)
        assert migrate(conn) == []  # idempotent: second run changes nothing
    finally:
        conn.close()
    init_db(path)  # and a second startup is fine too


def test_api_works_on_migrated_database(tmp_path):
    from fastapi.testclient import TestClient

    from todo_server.main import create_app
    from todo_server.security import create_token

    path = str(tmp_path / "old.db")
    raw = sqlite3.connect(path)
    raw.executescript(V1_SCHEMA)
    raw.commit()
    raw.close()
    init_db(path)
    conn = connect(path)
    token = create_token(conn, "klaus", "test")
    conn.close()
    with TestClient(create_app(path)) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        tasks = {t["id"]: t for t in c.get("/api/v1/sync").json()["tasks"]}
        assert tasks[2]["completed_at"] == "T2" and tasks[1]["subtasks"] == []
        assert c.patch("/api/v1/lists/1", json={"version": 1, "color": "#ff4fd8"}).json()["color"] == "#ff4fd8"


# ---------------------------------------------------------------- PWA (installable app)

def test_pwa_files(anon):
    import json
    html = anon.get("/").text
    assert 'rel="manifest"' in html and 'rel="apple-touch-icon"' in html
    m = anon.get("/static/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    manifest = json.loads(m.text)
    assert manifest["display"] == "standalone" and manifest["scope"] == "/"
    for icon in manifest["icons"]:
        r = anon.get(icon["src"])
        assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    sw = anon.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert "/api/" not in sw.text.split("SHELL = [")[1].split("]")[0]  # API never cached
    assert anon.get("/apple-touch-icon.png").status_code == 200
    # the service worker source is only served from the root, backups stay private
    assert anon.get("/static/sw.js").status_code == 404
    assert anon.get("/static/app.js.bak-2026-12-09").status_code == 404
