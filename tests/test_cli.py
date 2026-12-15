"""Run the real CLI against the API through FastAPI's TestClient (no network)."""

import json

import pytest

from todo_cli.main import main as todo


@pytest.fixture
def cli(client, tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "cli.json"
    monkeypatch.setenv("TODO_CLI_CONFIG", str(cfg))
    monkeypatch.delenv("TODO_SERVER", raising=False)
    monkeypatch.delenv("TODO_TOKEN", raising=False)

    def run(*argv):
        code = todo(list(argv), http=client)
        out = capsys.readouterr()
        return code, out.out + out.err

    run.config_file = cfg
    return run


def test_add_list_done_edit_delete(cli):
    code, out = cli("add", "Write CV", "--list", "Job", "--due", "2026-12-31", "-p", "1", "-t", "career")
    assert code == 0 and "Created list 'Job'" in out and "Added #1" in out

    code, out = cli("list")
    assert code == 0 and "Write CV" in out and "@Job" in out and "#career" in out and "P1" in out

    code, out = cli("edit", "1", "--title", "Write CV v2", "--priority", "2")
    assert code == 0 and "version 2" in out

    code, out = cli("done", "1")
    assert code == 0 and "Done #1" in out
    assert "No tasks." in cli("list")[1]
    assert "[x]" in cli("list", "--all")[1]

    code, out = cli("list", "--all", "--json")
    assert json.loads(out)[0]["title"] == "Write CV v2"

    assert cli("delete", "1")[0] == 0
    assert "No tasks." in cli("list", "--all")[1]


def test_lists_command(cli):
    assert "Created list 'Home'" in cli("lists", "--add", "Home")[1]
    cli("add", "Fix bike", "-l", "home")
    code, out = cli("lists")
    assert "Home" in out and "1 open" in out
    assert cli("lists", "--delete", "Home")[0] == 0
    assert "No lists." in cli("lists")[1]


def test_status_and_sync(cli):
    cli("add", "one")
    code, out = cli("status")
    assert code == 0 and "User:       alice" in out and "Last sync:  never" in out

    code, out = cli("sync")
    assert code == 0 and "1 task change(s)" in out
    assert "last_sync" in json.loads(cli.config_file.read_text())

    assert "0 task change(s)" in cli("sync")[1]
    cli("add", "two")
    assert "Changed since last sync: 1 task(s)" in cli("status")[1]


def test_missing_task_and_bad_token(cli, anon):
    code, out = cli("done", "999")
    assert code == 1 and "404" in out
    code = todo(["list"], http=anon)  # no Authorization header
    assert code == 1


def test_config_command(cli):
    code, out = cli("config", "--server", "http://example:8000", "--token", "todo_abcdefghijklmnop")
    saved = json.loads(cli.config_file.read_text())
    assert saved == {"server": "http://example:8000", "token": "todo_abcdefghijklmnop"}
    assert "todo_abcdefghijklmnop" not in out  # token is masked in output
