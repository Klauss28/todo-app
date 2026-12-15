"""`todo` command-line client. Talks to the REST API with a bearer token.

Config file: ~/.todo-cli.json  (override path with TODO_CLI_CONFIG)
Env overrides: TODO_SERVER, TODO_TOKEN
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

import httpx

DEFAULT_SERVER = "http://127.0.0.1:8000"


class CliError(Exception):
    pass


# ---------------------------------------------------------------- config

def config_path() -> Path:
    return Path(os.environ.get("TODO_CLI_CONFIG", Path.home() / ".todo-cli.json"))


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if os.environ.get("TODO_SERVER"):
        cfg["server"] = os.environ["TODO_SERVER"]
    if os.environ.get("TODO_TOKEN"):
        cfg["token"] = os.environ["TODO_TOKEN"]
    cfg.setdefault("server", DEFAULT_SERVER)
    return cfg


def save_config(path: Path, cfg: dict) -> None:
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # best effort; on Windows the file lives in your profile folder
    except OSError:
        pass


def make_client(cfg: dict) -> httpx.Client:
    if not cfg.get("token"):
        raise CliError("No token configured. Run: todo config --server URL --token TOKEN")
    return httpx.Client(base_url=cfg["server"].rstrip("/"),
                        headers={"Authorization": f"Bearer {cfg['token']}"}, timeout=10)


# ---------------------------------------------------------------- api helpers

def call(http: httpx.Client, method: str, path: str, **kw):
    try:
        r = http.request(method, "/api/v1" + path, **kw)
    except httpx.HTTPError as e:
        raise CliError(f"Cannot reach server: {e}") from e
    if r.status_code == 401:
        raise CliError("Unauthorized: token missing, wrong or revoked (see `todo config`).")
    if r.status_code == 409:
        raise CliError("Conflict: the item changed on another device. Run the command again.")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text
        raise CliError(f"Server error {r.status_code}: {detail}")
    return None if r.status_code == 204 else r.json()


def resolve_list(http: httpx.Client, name: str, create: bool = False) -> int:
    for lst in call(http, "GET", "/lists"):
        if lst["name"].lower() == name.lower():
            return lst["id"]
    if not create:
        raise CliError(f"No list named '{name}'")
    lst = call(http, "POST", "/lists", json={"name": name})
    print(f"Created list '{name}' (#{lst['id']})")
    return lst["id"]


def fmt_task(t: dict, list_names: dict[int, str]) -> str:
    box = "[x]" if t["done"] else "[ ]"
    parts = [f"{t['id']:>4} {box} P{t['priority']} {t['title']}"]
    if t["due_date"]:
        overdue = not t["done"] and t["due_date"] < date.today().isoformat()
        parts.append(f"due {t['due_date']}{' (OVERDUE)' if overdue else ''}")
    if t["list_id"]:
        parts.append(f"@{list_names.get(t['list_id'], t['list_id'])}")
    if t["tags"]:
        parts.append(" ".join("#" + x for x in t["tags"]))
    return "  ".join(parts)


# ---------------------------------------------------------------- commands

def cmd_add(http, args, cfg):
    body = {"title": args.title, "priority": args.priority, "tags": args.tag or [], "notes": args.notes or ""}
    if args.due:
        body["due_date"] = args.due
    if args.list:
        body["list_id"] = resolve_list(http, args.list, create=True)
    t = call(http, "POST", "/tasks", json=body)
    print(f"Added #{t['id']}: {t['title']}")


def cmd_list(http, args, cfg):
    params: dict = {}
    if args.list:
        params["list_id"] = resolve_list(http, args.list)
    if not args.all:
        params["done"] = "false"
    if args.tag:
        params["tag"] = args.tag
    if args.search:
        params["q"] = args.search
    if args.due_before:
        params["due_before"] = args.due_before
    tasks = call(http, "GET", "/tasks", params=params)
    names = {lst["id"]: lst["name"] for lst in call(http, "GET", "/lists")}
    if args.json:
        print(json.dumps(tasks, indent=2))
        return
    if not tasks:
        print("No tasks.")
    for t in tasks:
        print(fmt_task(t, names))


def _patch(http, task_id: int, changes: dict) -> dict:
    current = call(http, "GET", f"/tasks/{task_id}")
    return call(http, "PATCH", f"/tasks/{task_id}", json={"version": current["version"], **changes})


def cmd_done(http, args, cfg):
    for tid in args.ids:
        t = _patch(http, tid, {"done": not args.undo})
        print(f"{'Reopened' if args.undo else 'Done'} #{t['id']}: {t['title']}")


def cmd_edit(http, args, cfg):
    changes: dict = {}
    if args.title is not None:
        changes["title"] = args.title
    if args.notes is not None:
        changes["notes"] = args.notes
    if args.due is not None:
        changes["due_date"] = args.due or None  # --due "" clears the date
    if args.priority is not None:
        changes["priority"] = args.priority
    if args.tag is not None:
        changes["tags"] = args.tag
    if args.list is not None:
        changes["list_id"] = resolve_list(http, args.list, create=True) if args.list else None
    if not changes:
        raise CliError("Nothing to change. See `todo edit --help`.")
    t = _patch(http, args.id, changes)
    print(f"Updated #{t['id']} (version {t['version']})")


def cmd_delete(http, args, cfg):
    for tid in args.ids:
        call(http, "DELETE", f"/tasks/{tid}")
        print(f"Deleted #{tid}")


def cmd_lists(http, args, cfg):
    if args.add:
        lst = call(http, "POST", "/lists", json={"name": args.add})
        print(f"Created list '{lst['name']}' (#{lst['id']})")
        return
    if args.delete:
        lid = resolve_list(http, args.delete)
        call(http, "DELETE", f"/lists/{lid}")
        print(f"Deleted list '{args.delete}' (its tasks were kept, moved to no list)")
        return
    lists = call(http, "GET", "/lists")
    if not lists:
        print("No lists.")
    for lst in lists:
        print(f"{lst['id']:>4}  {lst['name']:<24} {lst['open_tasks']} open")


def cmd_status(http, args, cfg):
    """Sync status: who am I, is the server reachable, what changed since my last sync."""
    me = call(http, "GET", "/me")
    print(f"Server:     {cfg['server']}")
    print(f"User:       {me['user']} (token #{me['token_id']})")
    last = cfg.get("last_sync")
    print(f"Last sync:  {last or 'never'}")
    data = call(http, "GET", "/sync", params={"since": last} if last else {})
    label = "Changed since last sync" if last else "Items on server"
    print(f"{label}: {len(data['tasks'])} task(s), {len(data['lists'])} list(s)")


def cmd_sync(http, args, cfg):
    """Pull changes since the last sync and remember the server time as the new checkpoint."""
    last = cfg.get("last_sync")
    data = call(http, "GET", "/sync", params={"since": last} if last else {})
    names = {lst["id"]: lst["name"] for lst in call(http, "GET", "/lists")}
    for t in data["tasks"]:
        prefix = "deleted " if t["deleted_at"] else ""
        print(prefix + fmt_task(t, names))
    print(f"{len(data['tasks'])} task change(s), {len(data['lists'])} list change(s) since {last or 'the beginning'}")
    cfg_file = load_config_file_only(args.config_path)
    cfg_file["last_sync"] = data["server_time"]
    save_config(args.config_path, cfg_file)


def load_config_file_only(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def cmd_config(args) -> None:
    cfg = load_config_file_only(args.config_path)
    if args.server:
        cfg["server"] = args.server
    if args.token:
        cfg["token"] = args.token
        cfg.pop("last_sync", None)
    if args.server or args.token:
        save_config(args.config_path, cfg)
        print(f"Saved {args.config_path}")
    shown = dict(cfg)
    if shown.get("token"):
        shown["token"] = shown["token"][:9] + "..."
    print(json.dumps(shown, indent=2))


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="todo", description="To-do client for the Todo API")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("config", help="Set server URL and token")
    s.add_argument("--server")
    s.add_argument("--token")

    s = sub.add_parser("add", help="Add a task")
    s.add_argument("title")
    s.add_argument("--list", "-l", help="List name (created if missing)")
    s.add_argument("--due", "-d", help="Due date YYYY-MM-DD")
    s.add_argument("--priority", "-p", type=int, choices=[1, 2, 3, 4], default=3)
    s.add_argument("--tag", "-t", action="append", help="Tag (repeatable)")
    s.add_argument("--notes", "-n")
    s.set_defaults(func=cmd_add)

    s = sub.add_parser("list", aliases=["ls"], help="List tasks (open ones by default)")
    s.add_argument("--list", "-l", help="Only this list")
    s.add_argument("--all", "-a", action="store_true", help="Include done tasks")
    s.add_argument("--tag", "-t")
    s.add_argument("--search", "-s")
    s.add_argument("--due-before", help="YYYY-MM-DD")
    s.add_argument("--json", action="store_true", help="Raw JSON output")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("done", help="Mark task(s) done")
    s.add_argument("ids", type=int, nargs="+")
    s.add_argument("--undo", action="store_true", help="Reopen instead")
    s.set_defaults(func=cmd_done)

    s = sub.add_parser("edit", help="Change a task")
    s.add_argument("id", type=int)
    s.add_argument("--title")
    s.add_argument("--notes")
    s.add_argument("--due", help='YYYY-MM-DD, or "" to clear')
    s.add_argument("--priority", "-p", type=int, choices=[1, 2, 3, 4])
    s.add_argument("--tag", "-t", action="append", help="Replaces all tags (repeatable)")
    s.add_argument("--list", "-l", help='Move to list (created if missing), "" for none')
    s.set_defaults(func=cmd_edit)

    s = sub.add_parser("delete", aliases=["rm"], help="Delete task(s)")
    s.add_argument("ids", type=int, nargs="+")
    s.set_defaults(func=cmd_delete)

    s = sub.add_parser("lists", help="Show, add or delete lists")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--add", metavar="NAME")
    g.add_argument("--delete", metavar="NAME")
    s.set_defaults(func=cmd_lists)

    s = sub.add_parser("status", help="Sync status: server, user, changes since last sync")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("sync", help="Pull changes since last sync and update the checkpoint")
    s.set_defaults(func=cmd_sync)
    return p


def main(argv: list[str] | None = None, http: httpx.Client | None = None) -> int:
    """Entry point. Tests pass `http` (e.g. a FastAPI TestClient) to skip the network."""
    args = build_parser().parse_args(argv)
    args.config_path = config_path()
    try:
        if args.cmd == "config":
            cmd_config(args)
            return 0
        cfg = load_config(args.config_path)
        client = http or make_client(cfg)
        args.func(client, args, cfg)
        return 0
    except CliError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
