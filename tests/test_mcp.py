"""MCP tools, run in-process against a throwaway app (no network, no real database)."""
import asyncio
from datetime import date, timedelta

import httpx
import pytest

from todo_server.main import create_app
import todo_mcp.server as srv


class Tools:
    """Calls the async tools synchronously, against the app through httpx's ASGI transport."""

    def __init__(self, app, token):
        self.app, self.token = app, token

    def __getattr__(self, name):
        async def run(*a, **kw):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t") as c:
                return await getattr(srv.TodoTools(lambda: srv.Api(c, self.token)), name)(*a, **kw)
        return lambda *a, **kw: asyncio.run(run(*a, **kw))


@pytest.fixture
def tools(db_path, token):
    return Tools(create_app(db_path, with_mcp=False), token)


def test_tools_registered():
    mcp, _ = srv.build_mcp(lambda: None)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == set(srv.TOOL_ANNOTATIONS)
    assert len(names) == 12 and "delete_project" not in names


def test_add_list_complete_flow(tools):
    tools.create_project("Job", icon="💼")
    t = tools.add_task("Send CV", project="jo", due_date="today", tags=["#career"], checklist=["PDF", "Letter"])
    assert t["project"] == "Job" and t["due"] == date.today().isoformat() and t["tags"] == ["career"]
    assert [c["text"] for c in t["checklist"]] == ["PDF", "Letter"]
    tools.add_task("Inbox thing")
    tools.add_task("Later", due_date=(date.today() + timedelta(days=30)).isoformat())

    assert [x["title"] for x in tools.list_tasks("today")] == ["Send CV"]
    assert {x["title"] for x in tools.list_tasks("inbox")} == {"Later", "Inbox thing"}
    assert [x["title"] for x in tools.list_tasks(project="Job")] == ["Send CV"]
    assert [x["title"] for x in tools.list_tasks(search="cv")] == ["Send CV"]
    counts = {p["name"]: p["open_tasks"] for p in tools.list_projects()}
    assert counts == {"Inbox": 2, "Job": 1}

    item = tools.get_task(t["id"])["checklist"][0]
    assert tools.set_checklist_item(t["id"], item["id"], True)["checklist"][0]["done"] is True

    tools.complete_task(t["id"])
    assert [x["title"] for x in tools.list_tasks("completed")] == ["Send CV"]
    assert tools.list_tasks("today") == []
    tools.reopen_task(t["id"])
    assert len(tools.list_tasks("today")) == 1


def test_update_move_and_clear(tools):
    tools.create_project("Home")
    t = tools.add_task("Fix tap", due_date="tomorrow")
    u = tools.update_task(t["id"], project="home", due_date="", tags=["diy"], notes="washer 1/2 inch")
    assert u["project"] == "Home" and "due" not in u and u["tags"] == ["diy"] and u["notes"] == "washer 1/2 inch"
    assert tools.update_task(t["id"], project="inbox")["project"] == "Inbox"


def test_delete_and_restore(tools):
    t = tools.add_task("Oops")
    assert tools.delete_task(t["id"])["deleted"] == t["id"]
    assert tools.list_tasks() == []
    tools.restore_task(t["id"])
    assert [x["title"] for x in tools.list_tasks()] == ["Oops"]


def test_errors_are_clear(tools):
    with pytest.raises(srv.TodoError, match="No project named"):
        tools.add_task("x", project="nope")
    with pytest.raises(srv.TodoError, match="Date"):
        tools.add_task("x", due_date="someday")
    with pytest.raises(srv.TodoError, match="Not found"):
        tools.get_task(9999)
    # through the MCP layer the readable message is kept (a ToolError, not a hidden crash)
    from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
    mcp, _ = srv.build_mcp(lambda: (_ for _ in ()).throw(srv.TodoError("Not found.")))
    with pytest.raises(ToolError, match="Not found") as exc:
        asyncio.run(mcp.call_tool("get_task", {"task_id": 9999}))
    assert not isinstance(exc.value, UnexpectedToolError)


def test_bad_token_message(db_path):
    t = Tools(create_app(db_path, with_mcp=False), "todo_wrong")
    with pytest.raises(srv.TodoError, match="401"):
        t.list_projects()
