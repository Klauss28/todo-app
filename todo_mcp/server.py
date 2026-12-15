"""MCP server for the To-Do app: lets Claude (or any MCP client) read and change your tasks.

Two ways to run the same 12 tools:
- Local (stdio), for Claude Code / Claude Desktop on this PC:  .venv\\Scripts\\todo-mcp.exe
  Uses the CLI settings: ~/.todo-cli.json (`server`, `token`), or TODO_SERVER / TODO_TOKEN / TODO_CLI_CONFIG.
- Remote (streamable HTTP at /mcp inside the To-Do server), for claude.ai custom connectors:
  protected by the server's OAuth 2.1; each call runs with the caller's own access token and scopes.

The tools are thin clients of the REST API, so the API enforces auth and scopes in one place.
Tokens never appear in tool output.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

INSTRUCTIONS = """Klaus's self-hosted To-Do app (projects, tasks with due dates, tags, notes and checklists).
- Projects are called "lists" in the API; tools take the project *name* (case-insensitive, unique prefix ok).
  Tasks without a project are in the Inbox.
- Dates are YYYY-MM-DD; add_task/update_task also accept today, tomorrow, next week.
- Before changing or deleting a task, find its id with list_tasks.
- delete_task is a soft delete and can be undone with restore_task. There is no tool to delete a project.
"""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


class TodoError(ToolError):
    """A deliberate, user-facing error: its message is shown to the MCP client."""


class Api:
    """Async REST client for /api/v1 with one bearer token."""

    def __init__(self, client: httpx.AsyncClient, token: str):
        if not token:
            raise TodoError("No token configured. Run `todo config --token ...` or set TODO_TOKEN.")
        self.http, self.auth = client, {"Authorization": f"Bearer {token}"}

    async def call(self, method: str, path: str, **kw) -> Any:
        try:
            r = await self.http.request(method, "/api/v1" + path, headers=self.auth, **kw)
        except httpx.ConnectError as e:
            raise TodoError(f"To-Do server not reachable at {self.http.base_url} (is it running?)") from e
        if r.status_code == 401:
            raise TodoError("The token was rejected (401): expired, revoked or wrong. Sign in again.")
        if r.status_code == 403:
            raise TodoError("Not allowed with this sign-in: " + str(r.json().get("detail", "missing scope")))
        if r.status_code == 404:
            raise TodoError("Not found.")
        if r.status_code >= 400:
            raise TodoError(f"Server said {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None


def _parse_date(value: str) -> str:
    v = value.strip().lower()
    rel = {"today": 0, "tonight": 0, "tomorrow": 1, "tmr": 1, "next week": 7}
    if v in rel:
        return (date.today() + timedelta(days=rel[v])).isoformat()
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise TodoError(f"Date '{value}' not understood. Use YYYY-MM-DD, today, tomorrow or next week.")


def _short(t: dict, names: dict[int, str]) -> dict:
    out = {"id": t["id"], "title": t["title"], "project": names.get(t["list_id"], "Inbox")}
    if t["due_date"]:
        out["due"] = t["due_date"]
    if t["tags"]:
        out["tags"] = t["tags"]
    if t["done"]:
        out["done"] = True
        if t.get("completed_at"):
            out["completed_at"] = t["completed_at"]
    if t["notes"]:
        out["notes"] = t["notes"] if len(t["notes"]) <= 200 else t["notes"][:200] + "..."
    if t["subtasks"]:
        out["checklist"] = f"{sum(s['done'] for s in t['subtasks'])}/{len(t['subtasks'])} done"
    return out


def _full(t: dict, names: dict[int, str]) -> dict:
    out = _short(t, names)
    out["notes"] = t["notes"]
    out["checklist"] = [{"id": s["id"], "text": s["title"], "done": s["done"]} for s in t["subtasks"]]
    out["created_at"], out["updated_at"] = t["created_at"], t["updated_at"]
    return out


class TodoTools:
    """The tool implementations. `get_api` returns the Api to use for the current call."""

    def __init__(self, get_api: Callable[[], Api]):
        self.api = get_api

    # ------------------------------------------------ helpers
    async def _lists(self) -> list[dict]:
        return await self.api().call("GET", "/lists")

    async def _names(self) -> dict[int, str]:
        return {l["id"]: l["name"] for l in await self._lists()}

    async def _find_list(self, name: str) -> dict:
        lists = await self._lists()
        key = name.strip().lower()
        exact = [l for l in lists if l["name"].lower() == key]
        if exact:
            return exact[0]
        pref = [l for l in lists if l["name"].lower().startswith(key)]
        if len(pref) == 1:
            return pref[0]
        if not pref:
            raise TodoError(f"No project named '{name}'. Projects: {', '.join(l['name'] for l in lists)}")
        raise TodoError(f"'{name}' matches several projects: {', '.join(l['name'] for l in pref)}")

    async def _project_id(self, project: str | None) -> int | None:
        if project is None or project.strip().lower() in ("", "inbox"):
            return None
        return (await self._find_list(project))["id"]

    async def _patch(self, task_id: int, changes: dict) -> dict:
        """PATCH with the current version; retry once if it changed meanwhile."""
        for _ in range(2):
            cur = await self.api().call("GET", f"/tasks/{task_id}")
            try:
                return await self.api().call("PATCH", f"/tasks/{task_id}", json={"version": cur["version"], **changes})
            except TodoError as e:
                if "409" not in str(e):
                    raise
        raise TodoError("The task kept changing on the server; try again.")

    # ------------------------------------------------ tools
    async def list_projects(self) -> list[dict]:
        """List all projects with their open-task counts (plus the Inbox)."""
        tasks = await self.api().call("GET", "/tasks", params={"done": False, "limit": 1000})
        counts: dict[int | None, int] = {}
        for t in tasks:
            counts[t["list_id"]] = counts.get(t["list_id"], 0) + 1
        out = [{"name": "Inbox", "open_tasks": counts.get(None, 0)}]
        for l in await self._lists():
            out.append({"id": l["id"], "name": l["name"], "icon": l.get("icon"), "open_tasks": counts.get(l["id"], 0)})
        return out

    async def list_tasks(self, view: str = "open", project: str | None = None, tag: str | None = None,
                         search: str | None = None, limit: int = 100) -> list[dict]:
        """List tasks.

        view: open (default, all open tasks), inbox, today (overdue + due today), week (overdue + next 7 days),
              overdue, completed, all.
        project: only this project (name). tag: only tasks with this tag. search: text in title or notes.
        """
        params: dict[str, Any] = {"limit": max(1, min(limit, 1000))}
        today = date.today()
        v = view.strip().lower()
        if v not in ("open", "inbox", "today", "week", "overdue", "completed", "all"):
            raise TodoError("view must be one of: open, inbox, today, week, overdue, completed, all")
        if v != "all":
            params["done"] = v == "completed"
        if v == "inbox":
            params["no_list"] = True
        elif project:
            params["list_id"] = (await self._find_list(project))["id"]
        if v == "today":
            params["due_before"] = today.isoformat()
        elif v == "week":
            params["due_before"] = (today + timedelta(days=7)).isoformat()
        elif v == "overdue":
            params["due_before"] = (today - timedelta(days=1)).isoformat()
        if tag:
            params["tag"] = tag.lstrip("#")
        if search:
            params["q"] = search
        tasks = await self.api().call("GET", "/tasks", params=params)
        names = await self._names()
        if v == "completed":
            tasks.sort(key=lambda t: t.get("completed_at") or "", reverse=True)
        else:
            tasks.sort(key=lambda t: (t["due_date"] is None, t["due_date"] or "", t["id"]))
        return [_short(t, names) for t in tasks]

    async def get_task(self, task_id: int) -> dict:
        """Get one task with its full notes and checklist (item ids are needed for set_checklist_item)."""
        return _full(await self.api().call("GET", f"/tasks/{task_id}"), await self._names())

    async def add_task(self, title: str, project: str | None = None, due_date: str | None = None, notes: str = "",
                       tags: list[str] | None = None, checklist: list[str] | None = None) -> dict:
        """Add a task. project: project name (omit for Inbox). due_date: YYYY-MM-DD, today, tomorrow or next week.
        checklist: optional list of checklist items."""
        body: dict[str, Any] = {"title": title, "notes": notes, "tags": [t.lstrip("#") for t in tags or []],
                                "list_id": await self._project_id(project)}
        if due_date:
            body["due_date"] = _parse_date(due_date)
        t = await self.api().call("POST", "/tasks", json=body)
        for item in checklist or []:
            t = await self.api().call("POST", f"/tasks/{t['id']}/subtasks", json={"title": item})
        return _full(t, await self._names())

    async def update_task(self, task_id: int, title: str | None = None, notes: str | None = None,
                          due_date: str | None = None, project: str | None = None,
                          tags: list[str] | None = None) -> dict:
        """Change a task. Only the fields you pass change.
        due_date: YYYY-MM-DD/today/tomorrow/next week, or "" to remove it. project: name, or "inbox" to move it
        to the Inbox. tags: replaces all tags ([] removes them)."""
        changes: dict[str, Any] = {}
        if title is not None:
            changes["title"] = title
        if notes is not None:
            changes["notes"] = notes
        if due_date is not None:
            changes["due_date"] = _parse_date(due_date) if due_date.strip() else None
        if project is not None:
            changes["list_id"] = await self._project_id(project)
        if tags is not None:
            changes["tags"] = [t.lstrip("#") for t in tags]
        if not changes:
            raise TodoError("Nothing to change.")
        return _full(await self._patch(task_id, changes), await self._names())

    async def complete_task(self, task_id: int) -> dict:
        """Mark a task as done."""
        return _short(await self._patch(task_id, {"done": True}), await self._names())

    async def reopen_task(self, task_id: int) -> dict:
        """Mark a done task as open again."""
        return _short(await self._patch(task_id, {"done": False}), await self._names())

    async def delete_task(self, task_id: int) -> dict:
        """Delete a task (soft delete: restore_task brings it back)."""
        t = await self.api().call("GET", f"/tasks/{task_id}")
        await self.api().call("DELETE", f"/tasks/{task_id}")
        return {"deleted": task_id, "title": t["title"], "undo": f"restore_task({task_id})"}

    async def restore_task(self, task_id: int) -> dict:
        """Bring back a deleted task."""
        return _short(await self.api().call("POST", f"/tasks/{task_id}/restore"), await self._names())

    async def add_checklist_item(self, task_id: int, text: str) -> dict:
        """Add an item to a task's checklist."""
        t = await self.api().call("POST", f"/tasks/{task_id}/subtasks", json={"title": text})
        return _full(t, await self._names())

    async def set_checklist_item(self, task_id: int, item_id: int, done: bool = True, text: str | None = None) -> dict:
        """Tick or untick a checklist item (ids from get_task), optionally changing its text."""
        body: dict[str, Any] = {"done": done}
        if text is not None:
            body["title"] = text
        t = await self.api().call("PATCH", f"/tasks/{task_id}/subtasks/{item_id}", json=body)
        return _full(t, await self._names())

    async def create_project(self, name: str, icon: str | None = None, color: str | None = None) -> dict:
        """Create a project. icon: optional emoji. color: optional #rrggbb."""
        body = {"name": name, "icon": icon, "color": color}
        l = await self.api().call("POST", "/lists", json={k: v for k, v in body.items() if v is not None})
        return {"id": l["id"], "name": l["name"], "icon": l.get("icon"), "color": l.get("color")}


TOOL_ANNOTATIONS = {
    "list_projects": READ, "list_tasks": READ, "get_task": READ,
    "add_task": WRITE, "update_task": WRITE, "complete_task": WRITE, "reopen_task": WRITE,
    "delete_task": DELETE, "restore_task": WRITE, "add_checklist_item": WRITE, "set_checklist_item": WRITE,
    "create_project": WRITE,
}


def build_mcp(get_api: Callable[[], Api], **kwargs) -> tuple[MCPServer, TodoTools]:
    mcp = MCPServer("todo", title="To-Do app", instructions=INSTRUCTIONS, **kwargs)
    tools = TodoTools(get_api)
    for name, ann in TOOL_ANNOTATIONS.items():
        mcp.tool(name=name, annotations=ann)(getattr(tools, name))
    return mcp, tools


# ---------------------------------------------------------------- local stdio server

def _stdio_api_factory() -> Callable[[], Api]:
    from todo_cli.main import config_path, load_config

    cfg = load_config(config_path())
    holder: dict[str, Api] = {}

    def get() -> Api:
        if "api" not in holder:  # created lazily, inside the running event loop
            holder["api"] = Api(httpx.AsyncClient(base_url=cfg.get("server", "").rstrip("/"), timeout=15),
                                cfg.get("token", ""))
        return holder["api"]

    return get


def main() -> None:
    import logging
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no per-request log lines on stderr
    mcp, _ = build_mcp(_stdio_api_factory())
    mcp.run("stdio")
