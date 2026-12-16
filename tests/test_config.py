"""Settings must not depend on the folder a command is started from."""
from pathlib import Path

import pytest

from todo_server import admin, config


@pytest.fixture()
def project(tmp_path, monkeypatch):
    """A fake project folder, with the current folder set to somewhere else."""
    root, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    (root / "todo_server").mkdir(parents=True)
    elsewhere.mkdir()
    (root / "pyproject.toml").touch()
    monkeypatch.setattr(config, "__file__", str(root / "todo_server" / "config.py"))
    # setenv first, so monkeypatch also undoes what load_dotenv adds to os.environ
    for name in ("TODO_DB_PATH", "TODO_PUBLIC_URL"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(elsewhere)
    return root


def test_default_db_is_in_the_project(project):
    assert Path(config.get_settings().db_path) == project / "data" / "todo.db"


def test_dotenv_is_read_from_the_project(project):
    (project / ".env").write_text("TODO_DB_PATH=data/other.db\nTODO_PUBLIC_URL=https://todo.test/\n")
    (Path.cwd() / ".env").write_text("TODO_DB_PATH=wrong.db\n")
    settings = config.get_settings()
    assert Path(settings.db_path) == project / "data" / "other.db"
    assert settings.public_url == "https://todo.test"


def test_absolute_db_path_is_kept(project, tmp_path, monkeypatch):
    monkeypatch.setenv("TODO_DB_PATH", str(tmp_path / "abs.db"))
    assert Path(config.get_settings().db_path) == tmp_path / "abs.db"


def test_without_source_tree_uses_current_folder(project):
    (project / "pyproject.toml").unlink()
    assert Path(config.get_settings().db_path) == Path.cwd() / "data" / "todo.db"


def test_admin_from_another_folder_uses_the_project_db(project):
    assert admin.main(["create-token", "alice"]) == 0
    assert (project / "data" / "todo.db").is_file()
    assert list(Path.cwd().iterdir()) == []
