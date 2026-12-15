import pytest
from fastapi.testclient import TestClient

from todo_server.db import connect, init_db
from todo_server.main import create_app
from todo_server.security import create_token


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    init_db(path)
    return path


def _token(db_path, user="alice"):
    conn = connect(db_path)
    try:
        return create_token(conn, user, "test")
    finally:
        conn.close()


@pytest.fixture
def token(db_path):
    return _token(db_path)


@pytest.fixture
def anon(db_path):
    """Client without credentials."""
    with TestClient(create_app(db_path)) as c:
        yield c


@pytest.fixture
def client(db_path, token):
    with TestClient(create_app(db_path)) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


@pytest.fixture
def other_client(db_path):
    """A second user, to check isolation between users."""
    with TestClient(create_app(db_path)) as c:
        c.headers["Authorization"] = f"Bearer {_token(db_path, 'bob')}"
        yield c
