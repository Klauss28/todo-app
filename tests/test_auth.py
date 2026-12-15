import pytest

from todo_server.db import connect
from todo_server.security import hash_token


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/v1/tasks"), ("POST", "/api/v1/tasks"), ("GET", "/api/v1/lists"),
    ("GET", "/api/v1/sync"), ("GET", "/api/v1/me"), ("DELETE", "/api/v1/tasks/1"),
])
def test_401_without_token(anon, method, path):
    r = anon.request(method, path)
    assert r.status_code == 401
    # RFC 9728: the challenge tells OAuth clients where the protected-resource metadata is
    assert r.headers["www-authenticate"].startswith("Bearer ")
    assert "/.well-known/oauth-protected-resource" in r.headers["www-authenticate"]


def test_401_with_wrong_token(anon):
    r = anon.get("/api/v1/tasks", headers={"Authorization": "Bearer todo_wrong"})
    assert r.status_code == 401


def test_valid_token(client):
    r = client.get("/api/v1/me")
    assert r.status_code == 200 and r.json()["user"] == "alice"


def test_token_stored_hashed_only(db_path, token):
    conn = connect(db_path)
    rows = conn.execute("SELECT token_hash, token_prefix FROM api_tokens").fetchall()
    conn.close()
    assert rows[0]["token_hash"] == hash_token(token)
    assert all(token not in tuple(r) for r in rows)


def test_revoked_token(db_path, token, client):
    from todo_server.admin import main as admin
    assert client.get("/api/v1/me").status_code == 200
    assert admin(["--db", db_path, "revoke-token", "1"]) == 0
    assert client.get("/api/v1/me").status_code == 401


def test_admin_create_token(db_path, anon, capsys):
    from todo_server.admin import main as admin
    assert admin(["--db", db_path, "create-token", "carol", "--label", "phone"]) == 0
    token = capsys.readouterr().out.strip().splitlines()[-1]
    assert token.startswith("todo_")
    r = anon.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r.json()["user"] == "carol"
