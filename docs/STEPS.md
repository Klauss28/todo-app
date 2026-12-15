# From the Trello plan to the build

This file maps each card on the original Trello board to what was built.

| # | Trello card | What was built | Where |
|---|---|---|---|
| 1 | Define the core features | Tasks (title, notes, due date, priority 1-4, tags, done, timestamps) and lists; multi-user token auth; filters and search; sync with conflict detection; CLI and web clients; self-hosting | README "Features", `todo_server/models.py` |
| 2 | Setup your development environment | Project-local `.venv` built from the full Python 3.14 path; `pyproject.toml` with console scripts `todo` and `todo-admin`; `requirements*.txt`; `.env.example`; `.gitignore`; pytest config | README "Quick start on Windows", `pyproject.toml` |
| 3 | Design your database schema | Normalized SQLite schema: `users`, `api_tokens` (hash only), `lists`, `tasks`, `task_tags`; `version` and `deleted_at` columns for sync; indexes for sync and filters; partial unique index on list names | `todo_server/db.py`, README "Database schema" |
| 4 | Build the backend API | FastAPI REST API `/api/v1`: CRUD for lists and tasks, filters (list, done, tag, due range), search, paging, `/me`, `/health`, OpenAPI docs at `/docs`; bearer-token auth; per-user isolation | `todo_server/main.py`, `todo_server/security.py`, `todo_server/admin.py` |
| 5 | Create the CLI client | `todo` with `add`, `list`, `done`, `edit`, `delete`, `lists`, `status`, `sync`, `config`; config in `~/.todo-cli.json` or env vars; friendly 401/409 messages | `todo_cli/main.py` |
| 6 | Build the web frontend (optional but recommended) | Single static page with vanilla JS and CSS: token stored once in localStorage, list, add, tick done, filter by list, show done, search, create list | `todo_server/static/index.html` |
| 7 | Implement data sync and multi-device access | Server is the single source of truth; `updated_since` on `/tasks` and `/sync?since=` return deltas with tombstones and `server_time`; optimistic concurrency via `version` with 409 Conflict; one token per device, revocable | `todo_server/main.py` (`update_task`, `sync`), `tests/test_sync.py` |
| 8 | Setup deployment and hosting | Dockerfile (slim, non-root, HEALTHCHECK on `/health`); docker-compose with the SQLite file on a named volume; notes for a spare laptop on the LAN or Tailscale (incl. `tailscale serve` for HTTPS); backup command | `Dockerfile`, `docker-compose.yml`, README "Run with Docker" |

## Follow-up: task-manager web app (2026-12-09)

| Step | What was built | Where |
|---|---|---|
| Back up first | `index.html` -> `index.html.bak-2026-12-09b`; `data/todo.db` -> `data/todo.db.bak-2026-12-09` | `todo_server/static/`, `data/` |
| Schema v2 (additive migration) | `lists.color`, `lists.icon`, `tasks.completed_at`, `subtasks` table; `migrate()` adds missing columns with `ALTER TABLE` at startup; `PRAGMA user_version = 2` | `todo_server/db.py` |
| API additions | partial list PATCH (name/color/icon), `completed_at`, `POST /tasks/{id}/restore`, subtask endpoints; old payloads unchanged | `todo_server/main.py`, `todo_server/models.py` |
| Web app | hash-routed views (Inbox, Today + Overdue, Next 7 days, projects, tags, Completed, Search), quick-add parsing, detail panel with checklist, project dialog, undo toasts, neon/pastel synthwave background; priority hidden | `todo_server/static/index.html`, `app.js`, `app.css` |
| Static files | `/static/app.js` and `/static/app.css` served from a whitelist (backups stay private) | `todo_server/main.py` |
| Tests | 17 new tests | `tests/test_v2.py` |

## Verification (2026-12-09)

- `pytest`: 27 passed.
- Live run: started uvicorn on a free local port; created a token with `todo-admin create-token`; ran `todo config`, `todo add`, `todo list`, `todo status` and `python -m todo_cli lists` against it; checked that `/health` returns 200, `/` returns 200 (web page), `/docs` returns 200 (Swagger UI) and `/api/v1/tasks` without a token returns 401; then stopped the server.
- Not run: `docker compose build`. The Docker files were written but not built on this machine.

### Follow-up verification (2026-12-09)

- `pytest`: 44 passed (27 old + 17 new).
- Live run on port 8765 with a throwaway database and test token: login, all views, quick-add
  parsing (`friday #talk ~job`, `next week #outdoor`), detail panel edits (notes, tags, checklist),
  complete + undo, delete + undo, project create/rename/delete with confirmation, back/forward,
  phone layout (drawer, bottom bar, detail sheet). Server stopped and throwaway files deleted.
- Migration run once against a copy of `data/todo.db`: columns added, row counts and task rows
  unchanged, done tasks backfilled, second run a no-op, `integrity_check` ok. The real file was
  not modified.
