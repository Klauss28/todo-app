# todo-app

A small, self-hosted, multi-device to-do service. One FastAPI server with SQLite is the single
source of truth. A command-line client (`todo`) and a single-page web UI talk to it over a REST API
with per-user bearer tokens. It runs on Windows directly, or in Docker on a spare laptop on the
LAN or over Tailscale.

**Stack:** Python 3.11+, FastAPI, Pydantic, uvicorn, SQLite (standard library `sqlite3`, no ORM),
httpx, pytest. Web UI: a small single-page app in vanilla JavaScript and CSS (`index.html`, `app.js`,
`app.css`), no build step, no external fonts, CDNs or images, so it works offline.

![The Today view with a task open](docs/images/today.png)

<img src="docs/images/phone.png" alt="The Next 7 days view on a phone" width="300">

The tasks in the screenshots are made up.

## Features

- Tasks have a title, notes, due date, priority 1-4, tags, a done flag, a checklist (subtasks), and created/updated/completed timestamps. Lists ("projects" in the web UI) group tasks and have an optional colour and emoji icon.
- REST API under `/api/v1` with interactive OpenAPI docs at `/docs`. It has CRUD for lists and tasks, filters (list, done, tag, due before/after), full-text-ish search (`q`) and paging.
- Auth uses per-user API tokens created with an admin CLI. Only SHA-256 hashes are stored. Tokens can be revoked and every API call needs `Authorization: Bearer ...`.
- Sync works through `updated_since` on `/tasks` and a `/sync` endpoint that returns changes and deletions (tombstones) since a checkpoint. Optimistic concurrency uses a `version` field, and stale writes get `409 Conflict` with the current state in the body.
- CLI commands: `add`, `list`, `done`, `edit`, `delete`, `lists`, `status`, `sync`, `config`.
- Web app (see "Web app" below): views for Inbox, Today (with Overdue), Next 7 days, each project, Completed, tags and Search; quick-add with light natural-language parsing; a slide-in detail panel; projects with colour and icon; undo for complete and delete.
- Ops: `/health` endpoint, Dockerfile with HEALTHCHECK running as a non-root user, and docker-compose with the SQLite file on a named volume.

## Web app

Open `http://127.0.0.1:8000/`, paste a token once (it is kept in this browser's localStorage under
`todoToken`), and you get a task manager with a sidebar (a drawer plus a bottom bar on phones):

| View | URL | Shows |
|---|---|---|
| Inbox | `#/inbox` | open tasks without a project |
| Today | `#/today` | an **Overdue** group, then tasks due today |
| Next 7 days | `#/week` | Overdue, then one group per day for the next 7 days |
| Project | `#/project/<id>` | open tasks of the project; its completed tasks in a fold-out group |
| Tag | `#/tag/<tag>` | open tasks with that tag |
| Completed | `#/completed` | done tasks, grouped by completion date |
| Search | `#/search/<text>` | title, notes, tags, checklist items and project names |

Views switch without reloading the page, and back/forward work. The sidebar shows open-task
counts per view and per project.

- **Quick add** sits at the top of every view (except Search) and adds to the current context: the
  project you are in, today's date in Today/Next 7 days, or the Inbox. It understands:

  | Type | Example | Result |
  |---|---|---|
  | `today`, `tonight` | `Call mum today` | due today |
  | `tomorrow`, `tmr`, `tmrw` | `Gym tomorrow` | due tomorrow |
  | weekday (`friday`, `fri`, `next monday`) | `Rehearse demo friday` | next such day (today if it is that day) |
  | `next week`, `in 3 days`, `in 2 weeks` | `Renew passport in 2 weeks` | relative date |
  | ISO date | `Pay rent 2027-01-01` | that date |
  | `#tag` | `Buy strings #shopping` | adds a tag |
  | `~project`, `~"two words"`, `~two-words` | `Send CV ~job` | puts it in the project (exact or unique prefix, case-insensitive) |

  A preview under the input shows what was recognised before you press Enter. Only the first date
  word counts; Saturday and Sunday must be written out (`sat`/`sun` are too common in titles).
- **Detail panel:** click a task to edit title, due date (with Today/Tomorrow/Next week shortcuts),
  project, tags, notes and a checklist. Changes save as you go.
- **Complete** with the round check (a short animation), **delete** from the detail panel; both show
  an **Undo** toast.
- **Projects:** `+` next to "Projects" opens a dialog with name, one of 8 neon/pastel colours and an
  optional emoji. The `...` menu in a project view renames or deletes it. Deleting a project asks
  first and moves its tasks to the Inbox; tasks are never deleted with it.
- **Priority is not shown in the web app.** The field stays in the API and CLI (default 3).
- Keyboard: `n` focuses quick add, `/` opens search, `Esc` closes the panel or menu.
- Sync: the page loads a `/sync` snapshot and then pulls `/sync?since=` every 30 seconds and when
  the tab gets focus. A 409 conflict reloads the task from the server and says so.
- Motion: views fade and slide in, the background drifts and the grid scrolls. With
  `prefers-reduced-motion` (Windows: Settings > Accessibility > Visual effects > Animation effects
  off) nothing moves; only short fades remain.
- **Install as an app (PWA):** over HTTPS (for example `tailscale serve`), use Safari > Share >
  Add to Home Screen (iPhone) or Chrome > Install app / Add to Home screen (Android, desktop). It
  opens full-screen with its own icon. A service worker (`/sw.js`) caches only the page, script,
  styles and icons (network first), so the app opens without a connection; tasks always come from
  the server and `/api/...` is never cached. On iPhone the home-screen app has its own storage, so
  paste the token once more there. Icons are drawn by `scripts/make_icons.py` (standard library only).

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        CLI["todo CLI<br/>(httpx, ~/.todo-cli.json)"]
        WEB["Web page<br/>(vanilla JS, token in localStorage)"]
        OTHER["Any HTTP client<br/>(curl, scripts)"]
    end
    subgraph Server["Server (Windows / Docker on spare laptop)"]
        API["FastAPI app<br/>/api/v1/* (bearer auth)<br/>/health  /docs  /"]
        AUTH["Token check<br/>SHA-256 lookup"]
        DB[("SQLite<br/>todo.db on volume")]
        ADMIN["todo-admin<br/>create / list / revoke tokens"]
    end
    CLI -- "HTTPS/HTTP + Bearer" --> API
    WEB -- "fetch + Bearer" --> API
    OTHER --> API
    API --> AUTH --> DB
    API --> DB
    ADMIN --> DB
```

Devices reach the server over the LAN or a Tailscale tailnet. The server is the only writer, and
clients pull changes with `GET /api/v1/sync?since=<server_time>`.

## Database schema

```mermaid
erDiagram
    users ||--o{ api_tokens : has
    users ||--o{ lists : owns
    users ||--o{ tasks : owns
    lists |o--o{ tasks : groups
    tasks ||--o{ task_tags : tagged
    tasks ||--o{ subtasks : checklist
    users { int id PK
            text name UK
            text created_at }
    api_tokens { int id PK
                 int user_id FK
                 text label
                 text token_prefix
                 text token_hash UK
                 text created_at
                 text last_used_at
                 text revoked_at }
    lists { int id PK
            int user_id FK
            text name
            text color
            text icon
            int version
            text created_at
            text updated_at
            text deleted_at }
    tasks { int id PK
            int user_id FK
            int list_id FK
            text title
            text notes
            text due_date
            int priority
            int done
            int version
            text created_at
            text updated_at
            text deleted_at
            text completed_at }
    task_tags { int task_id PK
                text tag PK }
    subtasks { int id PK
               int task_id FK
               text title
               int done
               int position
               text created_at
               text updated_at }
```

The DDL lives in [`todo_server/db.py`](todo_server/db.py). Timestamps are fixed-width UTC strings
(`2026-12-09T10:00:00.123456Z`), so string comparison in SQL equals time comparison. Indexes cover
`(user_id, updated_at)` for sync and `(user_id, list_id)` and `(user_id, due_date)` for filters.
List names are unique per user among non-deleted lists (a partial unique index).

**Migrations.** `init_db` runs at every server start (and in `todo-admin`). It creates missing
tables and then `migrate()` adds missing columns with `ALTER TABLE ... ADD COLUMN`, so an older
`data/todo.db` upgrades in place without losing data. Schema v2 (2026-12-09) added `lists.color`,
`lists.icon`, `tasks.completed_at` and the `subtasks` table. Tasks that were already done get
`completed_at = updated_at` as a best guess. `PRAGMA user_version` records the schema version (2).
Changes are additive only. Back up the file before upgrading anyway.

## Quick start on Windows (PowerShell)

```powershell
cd path\to\todo-app

# 1. Virtual environment and dependencies
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. Optional config
Copy-Item .env.example .env

# 3. Run the tests
.\.venv\Scripts\python.exe -m pytest -q

# 4. Create a token (prints it once; the database only keeps its hash)
.\.venv\Scripts\todo-admin.exe create-token alex --label laptop
#   (same thing: .\.venv\Scripts\python.exe -m todo_server.admin create-token alex --label laptop)

# 5. Start the server
.\.venv\Scripts\python.exe -m uvicorn todo_server.main:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000/ (web UI; paste the token), http://127.0.0.1:8000/docs (API docs)
or http://127.0.0.1:8000/health.

To use the API from another device, bind to all interfaces with `--host 0.0.0.0` and allow port
8000 in Windows Defender Firewall (private networks only).

## CLI examples

In a second terminal:

```powershell
$todo = "C:\path\to\todo-app\.venv\Scripts\todo.exe"   # or: .\.venv\Scripts\python.exe -m todo_cli

& $todo config --server http://127.0.0.1:8000 --token todo_xxxxxxxx   # saved to ~\.todo-cli.json
& $todo add "Apply to IAM role at ACME" --list Job --due 2026-12-15 -p 1 -t career -t iam
& $todo add "Renew passport" -l Home -n "Book appointment online"
& $todo list                       # open tasks
& $todo list --all -l Job          # include done, one list
& $todo list -t career -s acme     # by tag + search
& $todo list --due-before 2026-12-31 --json
& $todo done 1                     # or: done 1 2 3, done 1 --undo
& $todo edit 2 --due 2027-01-10 -p 2 --list Admin
& $todo delete 2
& $todo lists                      # lists with open counts; --add NAME / --delete NAME
& $todo status                     # server, user, last sync, pending changes
& $todo sync                       # pull changes since last sync, move the checkpoint
```

Example output:

```
   1 [ ] P1 Apply to IAM role  due 2026-12-15  @Job  #career
```

Instead of the config file you can set the `TODO_SERVER` and `TODO_TOKEN` environment variables, and
`TODO_CLI_CONFIG` changes the config file location.

Token admin: `todo-admin list-tokens` and `todo-admin revoke-token <id>`.

## MCP server (use the app from Claude)

`todo_mcp/` is an MCP server (stdio, official `mcp` SDK 2.x) so Claude sessions can read and change
tasks. It is a thin API client like the CLI and reads the same settings (`~/.todo-cli.json`, or
`TODO_SERVER` / `TODO_TOKEN`), so the To-Do server must be running.

| Tool | Does |
|---|---|
| `list_projects` | projects with open-task counts, plus Inbox |
| `list_tasks` | `view` = open, inbox, today, week, overdue, completed, all; filter by `project`, `tag`, `search` |
| `get_task` | one task with full notes and checklist |
| `add_task` | title, project (name or prefix), due date (`YYYY-MM-DD`, today, tomorrow, next week), notes, tags, checklist |
| `update_task` | change title, notes, due date (`""` clears), project (`inbox` moves out), tags |
| `complete_task` / `reopen_task` | done / open again |
| `delete_task` / `restore_task` | soft delete and undo |
| `add_checklist_item` / `set_checklist_item` | checklist items |
| `create_project` | name, optional emoji and colour |

There is no tool to delete a project. Install and register (Claude Code, user scope):

```powershell
.venv\Scripts\python.exe -m pip install -e ".[mcp]"
```

Then add to `mcpServers` in `%USERPROFILE%\.claude.json` (or run `claude mcp add todo -s user -- <path>\todo-mcp.exe`):

```json
"todo": { "type": "stdio", "command": "C:\\path\\to\\todo-app\\.venv\\Scripts\\todo-mcp.exe", "args": [] }
```

New Claude sessions then have the `todo` tools. Tests: `tests/test_mcp.py`.

**Remote MCP (claude.ai web and phone).** The same 12 tools are also served by the To-Do server
itself at `/mcp` (streamable HTTP), protected by the OAuth 2.1 sign-in below. In claude.ai add a
custom connector with the URL `<TODO_PUBLIC_URL>/mcp`; Claude registers itself, sends you to the
sign-in page, and then works with your scopes. Each tool call runs against the API with that
access token, so the API's scope checks apply. claude.ai connects from Anthropic's servers, so this
only works once the server is reachable from the internet (for example `tailscale funnel`), which
is a deliberate choice: see "Sign in with OAuth 2.1". Tests: `tests/test_oauth.py`.

## Sign in with OAuth 2.1

The server is its own OAuth 2.1 authorization server, so the web app (and claude.ai) can sign in
with a user name and password instead of a pasted token. **API tokens keep working** for the CLI,
the local MCP server and scripts, and the web app still offers "Use an API token instead".

Set it up once:

```powershell
.venv\Scripts\todo-admin.exe set-password alex
```

and tell the server its public address (the OAuth issuer), for example in `.env`:

```
TODO_PUBLIC_URL=https://my-laptop.example.ts.net
```

| Endpoint | Purpose |
|---|---|
| `GET /.well-known/oauth-authorization-server` | RFC 8414 metadata |
| `GET /.well-known/oauth-protected-resource` (`/mcp` variant too) | RFC 9728 metadata; 401s point here |
| `POST /oauth/register` | RFC 7591 dynamic client registration (public clients, redirect https or localhost) |
| `GET/POST /oauth/authorize` | sign-in and consent page, authorization code + PKCE S256 only |
| `POST /oauth/token` | `authorization_code` and `refresh_token` grants |
| `POST /oauth/revoke` | RFC 7009; revoking a refresh token ends the whole sign-in |

Scopes: `todo:read` (GET) and `todo:write` (everything that changes data). API tokens have both.

Security choices: public clients only (no client secrets); PKCE S256 required; exact redirect-URI
match, and a bad client or redirect is shown as an error page, never redirected; codes single-use,
5 minutes, and a replayed code revokes the tokens it produced; access tokens 1 hour; refresh tokens
30 days, rotated on every use, and reuse of an old one signs that login out (theft detection);
codes and tokens stored only as SHA-256 hashes; scrypt password hashes; unknown users cost the same
time as wrong passwords; 5 failed sign-ins per user (20 per IP) in 15 minutes lock sign-in; the
sign-in page sends `X-Frame-Options: DENY`, a strict CSP and `no-store`; `iss` in the redirect
(RFC 9207) and `resource` binding (RFC 8707). The built-in web client (`todo-web`) may only redirect
to `/` on the host the browser is already using.

Admin: `todo-admin list-oauth` shows clients and active sign-ins; `todo-admin revoke-oauth <client_id>`
signs a client out everywhere.

Making it public: claude.ai needs the server on the internet. `tailscale funnel 443 on` would make
the whole app (web page, API, OAuth, `/mcp`) public at the same address; everything still needs a
token or a sign-in, but it is then exposed to scanners. Decide that deliberately; `tailscale funnel 443 off`
undoes it.

## Run with Docker

```bash
docker compose up -d --build
docker compose exec todo python -m todo_server.admin create-token alex --label phone
docker compose ps            # STATUS shows "healthy" once /health answers
curl http://localhost:8000/health
```

The database is `/data/todo.db` on the named volume `todo-data`, so it survives rebuilds. To back
it up:

```bash
docker compose exec todo python -c "import sqlite3; s=sqlite3.connect('/data/todo.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d)"
docker compose cp todo:/data/backup.db ./backup.db
```

Change the host port with `TODO_PORT=8080` in `.env`.

### Hosting on a spare laptop

**LAN:**
1. Install Docker (or use the Windows venv setup above with `--host 0.0.0.0`).
2. Give the laptop a fixed IP or a DHCP reservation in the router, for example `192.168.1.50`.
3. Open port 8000 in the laptop firewall for the private network profile only.
4. On each device: `todo config --server http://192.168.1.50:8000 --token <token-for-that-device>`.
5. Disable sleep on AC power so the server stays up, and keep the `restart: unless-stopped` policy.

**Tailscale (recommended for access away from home, with no port forwarding):**
1. Install Tailscale on the laptop and on your other devices, and sign in to the same tailnet.
2. Use the laptop's MagicDNS name: `todo config --server http://spare-laptop:8000 ...`.
3. Optional HTTPS: `tailscale serve --bg 8000` publishes `https://spare-laptop.<tailnet>.ts.net`
   with a valid certificate, inside the tailnet only. Then you can bind uvicorn/Docker to
   127.0.0.1 only.
4. Do not use Funnel (public internet) unless you add rate limiting first.

Bearer tokens travel in a header, so outside a trusted LAN use HTTPS (Tailscale serve or a reverse
proxy such as Caddy). Tailscale traffic is encrypted end to end even over plain HTTP.

## Start automatically after a reboot

`scripts\start-server.ps1` starts the server on 127.0.0.1:8000 (does nothing if the port is
already in use) and logs to `data\server.log` and `data\server-out.log`. To run it at every logon:

```powershell
Register-ScheduledTask -TaskName "Todo server" -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) -Action (New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\path\to\todo-app\scripts\start-server.ps1") -Settings (New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries)
```

`conhost.exe --headless` keeps it windowless; with a visible console, closing the window stops the server.
Remove it with `Unregister-ScheduledTask -TaskName "Todo server"`.

## Configuration

| Variable          | Default        | Used by | Meaning                     |
|-------------------|----------------|---------|-----------------------------|
| `TODO_DB_PATH`    | `data/todo.db` | server  | SQLite file; a relative path counts from the project folder |
| `TODO_LOG_LEVEL`  | `info`         | server  | reserved for logging        |
| `TODO_PUBLIC_URL` | `http://127.0.0.1:8000` | server | public base URL: OAuth issuer, `/mcp` resource |
| `TODO_PORT`       | `8000`         | compose | host port                   |
| `TODO_SERVER`     | from config    | CLI     | API base URL                |
| `TODO_TOKEN`      | from config    | CLI     | API token                   |
| `TODO_CLI_CONFIG` | `~/.todo-cli.json` | CLI | config file path           |

`.env` is read from the project folder at startup, whatever the current folder is, without overriding real environment variables. It is git-ignored, and
`.env.example` is the template.

## API overview

| Method | Path | Notes |
|---|---|---|
| GET | `/health` | no auth; checks DB |
| GET | `/api/v1/me` | who does this token belong to |
| GET/POST | `/api/v1/lists` | |
| GET/PATCH/DELETE | `/api/v1/lists/{id}` | PATCH needs `version` and is partial (`name`, `color` as `#rrggbb`, `icon`; `null` clears color/icon); DELETE keeps tasks (moved to no list) |
| GET | `/api/v1/tasks` | `list_id`, `no_list`, `done`, `tag`, `due_before`, `due_after`, `q`, `updated_since`, `limit`, `offset` |
| POST | `/api/v1/tasks` | |
| GET/PATCH/DELETE | `/api/v1/tasks/{id}` | PATCH is partial and needs `version`; setting `done` sets/clears `completed_at`; DELETE takes optional `?version=` |
| POST | `/api/v1/tasks/{id}/restore` | undo a delete (the task returns to the Inbox if its list was deleted meanwhile) |
| POST | `/api/v1/tasks/{id}/subtasks` | add a checklist item; returns the whole task |
| PATCH/DELETE | `/api/v1/tasks/{id}/subtasks/{sid}` | change `title`/`done`/`position` or remove; returns the whole task |
| GET | `/api/v1/sync?since=` | changed lists and tasks including tombstones, plus `server_time` for the next call |

## Design decisions

- **Server as the single source of truth with pull-based sync.** This avoids writing a conflict-free merge engine. Clients write directly and pull deltas. That is the right trade-off for one person with a few devices.
- **Optimistic concurrency.** Every row has a `version`. Updates must send the version they read. The `UPDATE ... WHERE version = ?` also catches races between the read and the write. A conflict returns 409 with the current row, so the client can show or merge it. This is the same idea as HTTP ETag/If-Match.
- **Soft deletes (tombstones).** Deleted rows keep `deleted_at`, so `updated_since` and `/sync` can tell other devices to remove them.
- **Opaque random tokens, hashed with SHA-256.** Tokens have 256 bits of entropy, so a fast hash is safe (bcrypt or argon2 is only needed for low-entropy passwords). Each device gets its own token, so you can revoke one device. The `todo_` prefix makes leaked tokens easy to spot with secret scanners. There are no passwords at all.
- **`sqlite3` without an ORM.** The SQL is short and visible, and parameterized queries prevent injection. WAL mode and a busy timeout handle the few concurrent writers. SQLite with one file on a volume is easy to back up.
- **Per-user isolation in every query** (`WHERE user_id = ?`). Another user's IDs return 404, not 403, so their existence is not leaked.
- **App factory (`create_app(db_path)`).** Each test gets its own temporary database. The CLI takes an injectable `httpx.Client`, so tests run the real CLI against FastAPI's `TestClient` without a network.
- **No frontend build chain.** The web app is three static files served by FastAPI (`/`, and only `app.js` and `app.css` under `/static/`, so backups in the folder are never served). It uses the same API as the CLI and needs no CORS, because it is served from the same origin.
- **Subtasks travel with their task.** Every checklist change bumps the parent task's `version` and `updated_at`, and tasks carry their `subtasks` in the JSON, so sync and conflict detection need nothing new.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

The 44 tests cover:
- health, `/` and `/docs`
- list and task CRUD and validation
- filters and search, including a literal `%`
- user isolation
- 401 without a token, with a wrong token and with a revoked token
- hashed-only token storage and the admin CLI
- 409 on stale updates, deletes and list renames
- `updated_since` with tombstones and the `/sync` endpoint
- the CLI end to end (add, list, edit, done, delete, lists, status, sync, config)
- schema v2: project colour/icon and partial list updates, `completed_at`, subtasks (incl. isolation
  and sync), restore after delete, the static app files (and that backups are not served), no
  priority and no external URLs in the web app, and the in-place migration of a v1 database

## What I'd add next

- A monotonic change counter (`change_seq`) instead of timestamps for sync checkpoints. A timestamp checkpoint can in theory miss a write that commits slightly after its timestamp.
- Offline queue in the CLI and web page (local cache + replay with 409 handling).
- Recurring tasks and reminders.
- Token scopes (read-only), token expiry, and rate limiting on auth failures.
- OIDC login for the web UI (for example Authentik or Keycloak) next to the API tokens.
- Structured JSON logging and Prometheus metrics.
- CI with GitHub Actions: tests, ruff, and a Docker image build with a Trivy scan.

## Layout

```
todo-app/
├── todo_server/         FastAPI app, DB, auth, admin CLI, static web page
│   ├── main.py          routes + app factory
│   ├── db.py            schema + sqlite3 helpers
│   ├── security.py      token generate/hash/lookup
│   ├── models.py        Pydantic models (OpenAPI)
│   ├── admin.py         todo-admin: create/list/revoke tokens
│   ├── config.py        env / .env settings
│   └── static/          index.html, app.js, app.css (web app)
├── todo_cli/            `todo` client (python -m todo_cli)
├── tests/               pytest suite
├── docs/STEPS.md        original plan -> what was built
├── Dockerfile, docker-compose.yml, .env.example
└── pyproject.toml, requirements*.txt
```
