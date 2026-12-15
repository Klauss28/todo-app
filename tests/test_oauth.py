"""OAuth 2.1 authorization server, scope enforcement and the remote MCP endpoint."""
import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from todo_server.db import connect
from todo_server.main import create_app
from todo_server.security import create_token, set_password

PUBLIC = "http://testserver"
PASSWORD = "correct horse battery staple"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def c(db_path):
    conn = connect(db_path)
    set_password(conn, "alice", PASSWORD)
    conn.close()
    with TestClient(create_app(db_path, public_url=PUBLIC)) as client:
        yield client


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def register(c, redirect=REDIRECT):
    r = c.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": [redirect],
                                        "token_endpoint_auth_method": "none"})
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def authorize(c, client_id, challenge, *, redirect=REDIRECT, scope="todo:read todo:write", user="alice",
              password=PASSWORD, decision="allow", state="xyz", resource=None):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256", "scope": scope}
    if resource:
        params["resource"] = resource
    page = c.get("/oauth/authorize", params=params)
    assert page.status_code == 200, page.text
    assert page.headers["x-frame-options"] == "DENY" and "no-store" in page.headers["cache-control"]
    rid = re.search(r"name='request_id' value='([^']+)'", page.text).group(1)
    return c.post("/oauth/authorize", data={"request_id": rid, "username": user, "password": password,
                                            "decision": decision}, follow_redirects=False)


def login(c, client_id=None, scope="todo:read todo:write", resource=None):
    client_id = client_id or register(c)
    verifier, challenge = pkce()
    r = authorize(c, client_id, challenge, scope=scope, resource=resource)
    assert r.status_code == 303
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["state"] == ["xyz"] and q["iss"] == [PUBLIC]
    tok = c.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"][0],
                                       "redirect_uri": REDIRECT, "client_id": client_id, "code_verifier": verifier})
    assert tok.status_code == 200, tok.text
    return client_id, tok.json()


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


# ---------------------------------------------------------------- discovery

def test_metadata(c):
    m = c.get("/.well-known/oauth-authorization-server").json()
    assert m["issuer"] == PUBLIC and m["code_challenge_methods_supported"] == ["S256"]
    assert m["token_endpoint_auth_methods_supported"] == ["none"]
    assert m["registration_endpoint"] == PUBLIC + "/oauth/register"
    pr = c.get("/.well-known/oauth-protected-resource").json()
    assert pr["authorization_servers"] == [PUBLIC]
    mcp_pr = c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert mcp_pr["resource"].rstrip("/") == PUBLIC + "/mcp" and mcp_pr["authorization_servers"][0].rstrip("/") == PUBLIC


def test_register_validates_redirects(c):
    assert c.post("/oauth/register", json={"redirect_uris": ["http://evil.example/cb"]}).status_code == 400
    assert c.post("/oauth/register", json={"redirect_uris": ["https://x.example/cb#frag"]}).status_code == 400
    assert c.post("/oauth/register", json={"redirect_uris": []}).status_code == 400
    assert c.post("/oauth/register", json={"redirect_uris": ["http://127.0.0.1:3333/cb"]}).status_code == 201


# ---------------------------------------------------------------- the code flow

def test_full_flow_and_api_access(c):
    _, tok = login(c)
    assert tok["token_type"] == "Bearer" and tok["access_token"].startswith("tdo_at_") and tok["expires_in"] == 3600
    me = c.get("/api/v1/me", headers=bearer(tok["access_token"]))
    assert me.status_code == 200 and me.json()["user"] == "alice"
    assert c.post("/api/v1/tasks", json={"title": "via oauth"}, headers=bearer(tok["access_token"])).status_code == 201


def test_wrong_password_deny_and_rate_limit(c):
    cid = register(c)
    _, ch = pkce()
    r = authorize(c, cid, ch, password="wrong")
    assert r.status_code == 401 and "Wrong user or password" in r.text
    r = authorize(c, cid, ch, user="nobody")
    assert r.status_code == 401 and "Wrong user or password" in r.text
    r = authorize(c, cid, ch, decision="deny")
    assert r.status_code == 303 and "error=access_denied" in r.headers["location"]
    for _ in range(4):
        authorize(c, cid, ch, password="wrong")
    r = authorize(c, cid, ch)  # even the right password is refused while locked
    assert "Too many failed attempts" in r.text


def test_enter_key_submits_allow(c):
    """Browsers click the first submit button when Enter is pressed, so it must be Allow."""
    _, ch = pkce()
    page = c.get("/oauth/authorize", params={
        "response_type": "code", "client_id": register(c), "redirect_uri": REDIRECT,
        "code_challenge": ch, "code_challenge_method": "S256"})
    assert page.status_code == 200
    assert re.findall(r"<button[^>]*value='(\w+)'", page.text) == ["allow", "deny"]


def test_unknown_client_or_redirect_never_redirects(c):
    _, ch = pkce()
    base = {"response_type": "code", "code_challenge": ch, "code_challenge_method": "S256"}
    r = c.get("/oauth/authorize", params={**base, "client_id": "nope", "redirect_uri": REDIRECT}, follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers
    cid = register(c)
    r = c.get("/oauth/authorize", params={**base, "client_id": cid, "redirect_uri": "https://evil.example/cb"},
              follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers


def test_pkce_required_and_checked(c):
    cid = register(c)
    r = c.get("/oauth/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                                          "code_challenge": "x" * 43, "code_challenge_method": "plain"},
              follow_redirects=False)
    assert r.status_code == 303 and "error=invalid_request" in r.headers["location"]
    verifier, ch = pkce()
    code = parse_qs(urlsplit(authorize(c, cid, ch).headers["location"]).query)["code"][0]
    bad = c.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                       "client_id": cid, "code_verifier": secrets.token_urlsafe(48)})
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_grant"
    # the code was burned by the failed attempt
    again = c.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                         "client_id": cid, "code_verifier": verifier})
    assert again.status_code == 400


def test_code_replay_revokes_tokens(c):
    cid = register(c)
    verifier, ch = pkce()
    code = parse_qs(urlsplit(authorize(c, cid, ch).headers["location"]).query)["code"][0]
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": cid,
            "code_verifier": verifier}
    tok = c.post("/oauth/token", data=form).json()
    assert c.get("/api/v1/me", headers=bearer(tok["access_token"])).status_code == 200
    assert c.post("/oauth/token", data=form).status_code == 400
    assert c.get("/api/v1/me", headers=bearer(tok["access_token"])).status_code == 401


def test_refresh_rotation_and_reuse_detection(c):
    cid, tok = login(c)
    r1 = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                      "client_id": cid})
    assert r1.status_code == 200
    new = r1.json()
    assert new["refresh_token"] != tok["refresh_token"]
    assert c.get("/api/v1/me", headers=bearer(new["access_token"])).status_code == 200
    # the old refresh token is used again -> treated as stolen, the whole login is revoked
    r2 = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                      "client_id": cid})
    assert r2.status_code == 400
    assert c.get("/api/v1/me", headers=bearer(new["access_token"])).status_code == 401
    assert c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": new["refresh_token"],
                                        "client_id": cid}).status_code == 400


def test_scopes_enforced(c):
    _, tok = login(c, scope="todo:read")
    h = bearer(tok["access_token"])
    assert c.get("/api/v1/tasks", headers=h).status_code == 200
    r = c.post("/api/v1/tasks", json={"title": "no"}, headers=h)
    assert r.status_code == 403 and 'error="insufficient_scope"' in r.headers["www-authenticate"]
    cid = register(c)
    _, ch = pkce()
    r = c.get("/oauth/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                                          "code_challenge": ch, "code_challenge_method": "S256", "scope": "admin"},
              follow_redirects=False)
    assert "error=invalid_scope" in r.headers["location"]


def test_revoke_signs_out(c):
    cid, tok = login(c)
    assert c.post("/oauth/revoke", data={"token": tok["refresh_token"], "client_id": cid}).status_code == 200
    assert c.get("/api/v1/me", headers=bearer(tok["access_token"])).status_code == 401
    assert c.post("/oauth/revoke", data={"token": "unknown"}).status_code == 200  # RFC 7009


def test_resource_indicator(c):
    _, tok = login(c, resource=PUBLIC + "/mcp")
    assert c.get("/api/v1/me", headers=bearer(tok["access_token"])).status_code == 200
    cid = register(c)
    _, ch = pkce()
    r = c.get("/oauth/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                                          "code_challenge": ch, "code_challenge_method": "S256",
                                          "resource": "https://other.example/"}, follow_redirects=False)
    assert "error=invalid_target" in r.headers["location"]


def test_api_tokens_still_work(c, db_path):
    conn = connect(db_path)
    token = create_token(conn, "alice", "laptop")
    conn.close()
    assert c.get("/api/v1/me", headers=bearer(token)).json()["user"] == "alice"
    assert c.post("/api/v1/tasks", json={"title": "classic"}, headers=bearer(token)).status_code == 201


def test_web_client_same_origin_only(db_path):
    with TestClient(create_app(db_path, public_url=PUBLIC), base_url="http://localhost") as web:
        _, ch = pkce()
        p = {"response_type": "code", "client_id": "todo-web", "code_challenge": ch, "code_challenge_method": "S256"}
        assert web.get("/oauth/authorize", params={**p, "redirect_uri": "http://localhost/"}).status_code == 200
        r = web.get("/oauth/authorize", params={**p, "redirect_uri": "https://evil.example/"}, follow_redirects=False)
        assert r.status_code == 400 and "location" not in r.headers
        r = web.get("/oauth/authorize", params={**p, "redirect_uri": "http://localhost/other"}, follow_redirects=False)
        assert r.status_code == 400


# ---------------------------------------------------------------- remote MCP endpoint

def _rpc(c, h, method, params=None, rid=1, session=None):
    headers = {**h, "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-06-18"}
    if session:
        headers["Mcp-Session-Id"] = session
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if rid is not None:
        body["id"] = rid
    r = c.post("/mcp", headers=headers, content=json.dumps(body))
    data = None
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                data = json.loads(line[5:])
    elif r.content:
        data = r.json()
    return r, data


def test_mcp_requires_oauth(c):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
               headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401
    assert "oauth-protected-resource" in r.headers["www-authenticate"]
    r, _ = _rpc(c, bearer("tdo_at_made_up"), "initialize")
    assert r.status_code == 401


def test_mcp_tools_with_oauth_token(c):
    _, tok = login(c, resource=PUBLIC + "/mcp")
    h = bearer(tok["access_token"])
    r, init = _rpc(c, h, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}})
    assert r.status_code == 200, r.text
    sid = r.headers.get("mcp-session-id")
    _rpc(c, h, "notifications/initialized", rid=None, session=sid)
    _, tools = _rpc(c, h, "tools/list", rid=2, session=sid)
    assert "add_task" in {t["name"] for t in tools["result"]["tools"]}
    _, res = _rpc(c, h, "tools/call", {"name": "add_task", "arguments": {"title": "From claude.ai"}}, rid=3, session=sid)
    assert res["result"].get("isError") is not True, res
    _, res = _rpc(c, h, "tools/call", {"name": "list_tasks", "arguments": {}}, rid=4, session=sid)
    assert "From claude.ai" in json.dumps(res["result"])


def test_mcp_read_only_token_cannot_write(c):
    _, tok = login(c, scope="todo:read")
    h = bearer(tok["access_token"])
    r, _ = _rpc(c, h, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}})
    sid = r.headers.get("mcp-session-id")
    _rpc(c, h, "notifications/initialized", rid=None, session=sid)
    _, res = _rpc(c, h, "tools/call", {"name": "add_task", "arguments": {"title": "nope"}}, rid=2, session=sid)
    assert res["result"]["isError"] is True and "todo:write" in json.dumps(res["result"])
