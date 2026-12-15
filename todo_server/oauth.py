"""OAuth 2.1 authorization server for the To-Do app.

The app is both the authorization server (this module) and the resource server (the REST API and
the MCP endpoint at /mcp). Classic API tokens (`todo_...`) keep working next to OAuth.

What it implements:
- RFC 8414 authorization-server metadata   GET  /.well-known/oauth-authorization-server
- RFC 9728 protected-resource metadata     GET  /.well-known/oauth-protected-resource  (API)
                                           (the MCP mount serves .../oauth-protected-resource/mcp)
- RFC 7591 dynamic client registration     POST /oauth/register   (public clients only)
- Authorization code + PKCE (S256 only)    GET/POST /oauth/authorize  (password sign-in + consent page)
- Token endpoint                           POST /oauth/token  (authorization_code, refresh_token)
- RFC 7009 revocation                      POST /oauth/revoke
- RFC 9207 `iss` in the authorization response, RFC 8707 `resource` (audience) on tokens.

Security choices: public clients only (no client secrets to leak); PKCE required; exact redirect-URI
match; codes single-use, 5 minutes, and a reused code revokes everything issued from it; access tokens
1 hour; refresh tokens 30 days and rotated on every use, a reused refresh token revokes the whole login
("family"); codes and tokens stored only as SHA-256 hashes; scrypt password hashes; failed sign-ins
rate-limited per user and per IP; the sign-in page cannot be framed and is never cached.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .db import connect, to_utc_str, utcnow
from .security import hash_token, verify_password

SCOPES = ("todo:read", "todo:write")
WEB_CLIENT_ID = "todo-web"          # the app's own web page; built in, redirect must be same-origin "/"
CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
PENDING_TTL = 600                   # seconds a sign-in page stays valid
MAX_CLIENTS = 100
FAIL_WINDOW, FAIL_MAX_USER, FAIL_MAX_IP = 15 * 60, 5, 20

ACCESS_PREFIX, REFRESH_PREFIX = "tdo_at_", "tdo_rt_"


# ---------------------------------------------------------------- helpers

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status,
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _parse_scope(raw: str | None) -> str | None:
    """Space-separated scopes -> normalised string; None if any scope is unknown. Empty = all."""
    if not raw or not raw.strip():
        return " ".join(SCOPES)
    parts = raw.split()
    if any(p not in SCOPES for p in parts):
        return None
    return " ".join(s for s in SCOPES if s in parts)


def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not (43 <= len(verifier) <= 128):
        return False
    digest = hashlib.sha256(verifier.encode("ascii", "ignore")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return secrets.compare_digest(computed, challenge)


def _is_loopback(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1", "[::1]")


def _valid_redirect_uri(uri: str) -> bool:
    try:
        u = urlsplit(uri)
    except ValueError:
        return False
    if u.fragment or not u.netloc:
        return False
    return u.scheme == "https" or (u.scheme == "http" and _is_loopback(u.hostname))


def issuer(request: Request) -> str:
    return request.app.state.public_url


def _resources(request: Request) -> set[str]:
    base = issuer(request)
    return {base, base + "/", base + "/mcp", base + "/mcp/"}


def as_metadata(base: str) -> dict:
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(SCOPES),
        "authorization_response_iss_parameter_supported": True,
    }


# ---------------------------------------------------------------- clients

def _get_client(db: sqlite3.Connection, client_id: str) -> dict | None:
    if client_id == WEB_CLIENT_ID:
        return {"client_id": WEB_CLIENT_ID, "client_name": "To-Do web app", "redirect_uris": None}
    row = db.execute("SELECT * FROM oauth_clients WHERE client_id = ? AND revoked_at IS NULL",
                     (client_id,)).fetchone()
    if row is None:
        return None
    return {"client_id": row["client_id"], "client_name": row["client_name"],
            "redirect_uris": json.loads(row["redirect_uris"])}


def _redirect_allowed(request: Request, client: dict, redirect_uri: str) -> bool:
    if client["redirect_uris"] is not None:
        return redirect_uri in client["redirect_uris"]          # exact match only
    # Built-in web client: back to "/" on the very host the browser is using.
    u = urlsplit(redirect_uri)
    host = request.headers.get("host", "")
    return (u.path == "/" and not u.query and not u.fragment and u.netloc == host
            and (u.scheme == "https" or (u.scheme == "http" and _is_loopback(u.hostname))))


# ---------------------------------------------------------------- tokens

def _issue_tokens(db: sqlite3.Connection, *, family_id: str, client_id: str, user_id: int, scope: str,
                  resource: str | None) -> dict:
    now = _now()
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    for token, kind, ttl in ((access, "access", ACCESS_TTL), (refresh, "refresh", REFRESH_TTL)):
        db.execute("INSERT INTO oauth_tokens (token_hash, kind, family_id, client_id, user_id, scope, resource,"
                   " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (hash_token(token), kind, family_id, client_id, user_id, scope, resource,
                    to_utc_str(now), to_utc_str(now + ttl)))
    db.commit()
    return {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": refresh, "scope": scope}


def _revoke_family(db: sqlite3.Connection, family_id: str) -> None:
    db.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE family_id = ? AND revoked_at IS NULL",
               (utcnow(), family_id))
    db.commit()


def lookup_access_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """Valid (not expired, not revoked) OAuth access token -> row with user and scope."""
    if not token.startswith(ACCESS_PREFIX):
        return None
    return conn.execute(
        "SELECT t.id AS token_id, t.scope, t.client_id, t.expires_at, t.resource,"
        " u.id AS user_id, u.name AS user_name"
        " FROM oauth_tokens t JOIN users u ON u.id = t.user_id"
        " WHERE t.token_hash = ? AND t.kind = 'access' AND t.revoked_at IS NULL AND t.expires_at > ?",
        (hash_token(token), utcnow())).fetchone()


# ---------------------------------------------------------------- sign-in page

_PAGE_CSS = """
body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.45 system-ui,sans-serif;color:#f4ecff;
background:linear-gradient(160deg,#1a1336,#3b1a63 60%,#5a1f6e)}
.card{width:min(380px,92vw);background:rgba(20,14,44,.82);border:1px solid #b26bff55;border-radius:18px;
padding:26px 24px;box-shadow:0 0 40px #ff4fd833}
h1{margin:0 0 4px;font-size:22px;color:#ffe680}p{margin:6px 0 14px;color:#d8c8ff}
label{display:block;font-size:13px;color:#c8b6ff;margin:10px 0 4px}
input{width:100%;box-sizing:border-box;padding:11px 12px;border-radius:10px;border:1px solid #b26bff88;
background:#120c2a;color:#fff;font-size:16px}
.scopes{margin:12px 0;padding:10px 12px;border-radius:10px;background:#120c2a;font-size:14px}
.row{display:flex;flex-direction:row-reverse;gap:10px;margin-top:18px}button{flex:1;padding:11px;border-radius:10px;border:0;font-size:16px;cursor:pointer}
.ok{background:linear-gradient(90deg,#ff4fd8,#b26bff);color:#fff;font-weight:600}.no{background:#2a2050;color:#d8c8ff}
.err{color:#ff6b8b;font-size:14px;margin:8px 0}
"""

_SCOPE_TEXT = {"todo:read": "See your projects and tasks", "todo:write": "Add, change, complete and delete tasks"}


def _page(body: str, status: int = 200) -> HTMLResponse:
    doc = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
           f"content='width=device-width,initial-scale=1'><title>Sign in - Todo</title>"
           f"<style>{_PAGE_CSS}</style></head><body><div class='card'>{body}</div></body></html>")
    return HTMLResponse(doc, status_code=status, headers={
        "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff"})


def _error_page(message: str, status: int = 400) -> HTMLResponse:
    return _page(f"<h1>Can't sign in</h1><p>{html.escape(message)}</p>", status)


def _login_form(request_id: str, client_name: str, scope: str, error: str = "", username: str = "") -> HTMLResponse:
    scopes = "".join(f"<div>&#10003; {html.escape(_SCOPE_TEXT[s])}</div>" for s in scope.split())
    err = f"<div class='err'>{html.escape(error)}</div>" if error else ""
    return _page(
        f"<h1>Sign in to Todo</h1><p><b>{html.escape(client_name)}</b> wants to:</p>"
        f"<div class='scopes'>{scopes}</div>{err}"
        f"<form method='post' action='/oauth/authorize'>"
        f"<input type='hidden' name='request_id' value='{html.escape(request_id)}'>"
        f"<label for='u'>User</label><input id='u' name='username' autocomplete='username' required "
        f"value='{html.escape(username)}'>"
        f"<label for='p'>Password</label><input id='p' type='password' name='password' "
        f"autocomplete='current-password' required>"
        # Allow comes first: pressing Enter in a field clicks the form's first submit button.
        f"<div class='row'><button class='ok' name='decision' value='allow'>Allow</button>"
        f"<button class='no' name='decision' value='deny' formnovalidate>Cancel</button></div></form>",
        401 if error else 200)


def _redirect(uri: str, params: dict) -> RedirectResponse:
    sep = "&" if urlsplit(uri).query else "?"
    return RedirectResponse(uri + sep + urlencode({k: v for k, v in params.items() if v is not None}),
                            status_code=303, headers={"Cache-Control": "no-store"})


class _Limiter:
    """Counts failed sign-ins per key in a sliding window (in memory; resets on restart)."""

    def __init__(self) -> None:
        self.fails: dict[str, list[float]] = {}

    def blocked(self, key: str, limit: int) -> bool:
        cutoff = time.monotonic() - FAIL_WINDOW
        hits = [t for t in self.fails.get(key, []) if t > cutoff]
        self.fails[key] = hits
        return len(hits) >= limit

    def fail(self, key: str) -> None:
        self.fails.setdefault(key, []).append(time.monotonic())

    def reset(self, key: str) -> None:
        self.fails.pop(key, None)


# ---------------------------------------------------------------- routes

def build_router() -> APIRouter:
    router = APIRouter(tags=["oauth"])
    pending: dict[str, dict[str, Any]] = {}
    limiter = _Limiter()

    def db_for(request: Request) -> sqlite3.Connection:
        return connect(request.app.state.db_path)

    @router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
    def metadata(request: Request) -> JSONResponse:
        return JSONResponse(as_metadata(issuer(request)))

    @router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
    def resource_metadata(request: Request) -> JSONResponse:
        base = issuer(request)
        return JSONResponse({"resource": base, "authorization_servers": [base], "scopes_supported": list(SCOPES),
                             "bearer_methods_supported": ["header"], "resource_name": "To-Do API"})

    @router.post("/oauth/register", include_in_schema=False)
    async def register(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            assert isinstance(body, dict)
        except Exception:
            return _json_error("invalid_client_metadata", "Body must be a JSON object")
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > 10 or \
                not all(isinstance(u, str) and len(u) <= 500 and _valid_redirect_uri(u) for u in uris):
            return _json_error("invalid_redirect_uri", "redirect_uris must be https (or http on localhost) URLs")
        for gt in body.get("grant_types") or ["authorization_code"]:
            if gt not in ("authorization_code", "refresh_token"):
                return _json_error("invalid_client_metadata", f"grant type {gt} not supported")
        name = str(body.get("client_name") or "Unnamed client")[:100]
        db = db_for(request)
        try:
            if db.execute("SELECT COUNT(*) FROM oauth_clients WHERE revoked_at IS NULL").fetchone()[0] >= MAX_CLIENTS:
                return _json_error("invalid_client_metadata", "Too many registered clients", 400)
            client_id = "tdc_" + secrets.token_urlsafe(16)
            now = utcnow()
            db.execute("INSERT INTO oauth_clients (client_id, client_name, redirect_uris, created_at)"
                       " VALUES (?, ?, ?, ?)", (client_id, name, json.dumps(uris), now))
            db.commit()
        finally:
            db.close()
        return JSONResponse(status_code=201, headers={"Cache-Control": "no-store"}, content={
            "client_id": client_id, "client_id_issued_at": int(time.time()), "client_name": name,
            "redirect_uris": uris, "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": " ".join(SCOPES)})

    @router.get("/oauth/authorize", include_in_schema=False)
    def authorize(request: Request) -> Response:
        q = request.query_params
        client_id, redirect_uri = q.get("client_id", ""), q.get("redirect_uri", "")
        db = db_for(request)
        try:
            client = _get_client(db, client_id)
        finally:
            db.close()
        # Problems with the client or redirect URI are never redirected (could be an open redirect).
        if client is None:
            return _error_page("Unknown application (client_id).")
        if not redirect_uri or not _redirect_allowed(request, client, redirect_uri):
            return _error_page("This application's redirect address is not registered.")
        state, iss = q.get("state"), issuer(request)

        def fail(error: str, desc: str) -> RedirectResponse:
            return _redirect(redirect_uri, {"error": error, "error_description": desc, "state": state, "iss": iss})

        if q.get("response_type") != "code":
            return fail("unsupported_response_type", "Only response_type=code is supported")
        challenge = q.get("code_challenge", "")
        if q.get("code_challenge_method") != "S256" or not (43 <= len(challenge) <= 128):
            return fail("invalid_request", "PKCE with code_challenge_method=S256 is required")
        scope = _parse_scope(q.get("scope"))
        if scope is None:
            return fail("invalid_scope", f"Allowed scopes: {' '.join(SCOPES)}")
        resource = q.get("resource")
        if resource and resource not in _resources(request):
            return fail("invalid_target", "Unknown resource")

        now = time.monotonic()
        for k in [k for k, v in pending.items() if v["expires"] < now]:
            del pending[k]
        if len(pending) > 500:
            return _error_page("Too many sign-ins in progress. Try again in a few minutes.", 429)
        request_id = secrets.token_urlsafe(24)
        pending[request_id] = {"client_id": client_id, "client_name": client["client_name"],
                               "redirect_uri": redirect_uri, "challenge": challenge, "scope": scope,
                               "resource": resource.rstrip("/") if resource else None, "state": state,
                               "expires": now + PENDING_TTL}
        return _login_form(request_id, client["client_name"], scope)

    @router.post("/oauth/authorize", include_in_schema=False)
    def authorize_submit(request: Request, request_id: str = Form(""), username: str = Form(""),
                         password: str = Form(""), decision: str = Form("")) -> Response:
        p = pending.get(request_id)
        if p is None or p["expires"] < time.monotonic():
            pending.pop(request_id, None)
            return _error_page("This sign-in page has expired. Start again from the app.")
        iss = issuer(request)
        if decision != "allow":
            pending.pop(request_id, None)
            return _redirect(p["redirect_uri"], {"error": "access_denied", "error_description": "The user said no",
                                                 "state": p["state"], "iss": iss})
        ip = request.client.host if request.client else "?"
        user_key, ip_key = "u:" + username.strip().lower(), "ip:" + ip
        if limiter.blocked(user_key, FAIL_MAX_USER) or limiter.blocked(ip_key, FAIL_MAX_IP):
            return _login_form(request_id, p["client_name"], p["scope"],
                               "Too many failed attempts. Wait 15 minutes and try again.", username)
        db = db_for(request)
        try:
            row = db.execute("SELECT id, password_hash FROM users WHERE name = ?", (username.strip(),)).fetchone()
            # Always run scrypt, so an unknown user (or one without a password) takes as long as a wrong password.
            stored = row["password_hash"] if row else None
            ok = verify_password(password, stored or _DUMMY_HASH) and stored is not None
            if not ok:
                limiter.fail(user_key)
                limiter.fail(ip_key)
                return _login_form(request_id, p["client_name"], p["scope"], "Wrong user or password.", username)
            limiter.reset(user_key)
            pending.pop(request_id, None)
            code = secrets.token_urlsafe(32)
            db.execute("INSERT INTO oauth_codes (code_hash, client_id, user_id, redirect_uri, code_challenge, scope,"
                       " resource, family_id, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (hash_token(code), p["client_id"], row["id"], p["redirect_uri"], p["challenge"], p["scope"],
                        p["resource"], secrets.token_urlsafe(12), to_utc_str(_now() + CODE_TTL)))
            db.commit()
        finally:
            db.close()
        return _redirect(p["redirect_uri"], {"code": code, "state": p["state"], "iss": iss})

    @router.post("/oauth/token", include_in_schema=False)
    def token(request: Request, grant_type: str = Form(""), code: str = Form(""), redirect_uri: str = Form(""),
              client_id: str = Form(""), code_verifier: str = Form(""), refresh_token: str = Form(""),
              scope: str = Form(""), resource: str = Form("")) -> JSONResponse:
        db = db_for(request)
        try:
            if _get_client(db, client_id) is None:
                return _json_error("invalid_client", "Unknown client_id", 401)
            if resource and resource not in _resources(request):
                return _json_error("invalid_target", "Unknown resource")

            if grant_type == "authorization_code":
                row = db.execute("SELECT * FROM oauth_codes WHERE code_hash = ?", (hash_token(code),)).fetchone()
                if row is None or row["client_id"] != client_id:
                    return _json_error("invalid_grant", "Invalid authorization code")
                if row["used_at"]:
                    _revoke_family(db, row["family_id"])           # replayed code: kill what it produced
                    return _json_error("invalid_grant", "Authorization code already used")
                db.execute("UPDATE oauth_codes SET used_at = ? WHERE code_hash = ?", (utcnow(), row["code_hash"]))
                db.commit()
                if row["expires_at"] <= utcnow():
                    return _json_error("invalid_grant", "Authorization code expired")
                if redirect_uri != row["redirect_uri"]:
                    return _json_error("invalid_grant", "redirect_uri does not match")
                if not _pkce_ok(code_verifier, row["code_challenge"]):
                    return _json_error("invalid_grant", "PKCE verification failed")
                tokens = _issue_tokens(db, family_id=row["family_id"], client_id=client_id, user_id=row["user_id"],
                                       scope=row["scope"], resource=row["resource"])
                return JSONResponse(tokens, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

            if grant_type == "refresh_token":
                row = db.execute("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh'",
                                 (hash_token(refresh_token),)).fetchone()
                if row is None or row["client_id"] != client_id or row["revoked_at"]:
                    return _json_error("invalid_grant", "Invalid refresh token")
                if row["used_at"]:
                    _revoke_family(db, row["family_id"])           # rotated token used again: likely stolen
                    return _json_error("invalid_grant", "Refresh token already used; signed out for safety")
                if row["expires_at"] <= utcnow():
                    return _json_error("invalid_grant", "Refresh token expired")
                new_scope = row["scope"]
                if scope:
                    asked = _parse_scope(scope)
                    if asked is None or not set(asked.split()) <= set(row["scope"].split()):
                        return _json_error("invalid_scope", "Cannot widen the scope on refresh")
                    new_scope = asked
                db.execute("UPDATE oauth_tokens SET used_at = ? WHERE id = ?", (utcnow(), row["id"]))
                tokens = _issue_tokens(db, family_id=row["family_id"], client_id=client_id, user_id=row["user_id"],
                                       scope=new_scope, resource=row["resource"])
                return JSONResponse(tokens, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

            return _json_error("unsupported_grant_type", "Use authorization_code or refresh_token")
        finally:
            db.close()

    @router.post("/oauth/revoke", include_in_schema=False)
    def revoke(request: Request, token: str = Form(""), client_id: str = Form("")) -> Response:
        db = db_for(request)
        try:
            row = db.execute("SELECT id, kind, family_id, client_id FROM oauth_tokens WHERE token_hash = ?",
                             (hash_token(token),)).fetchone()
            if row and (not client_id or client_id == row["client_id"]):
                if row["kind"] == "refresh":
                    _revoke_family(db, row["family_id"])           # signing out ends the whole login
                else:
                    db.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                               (utcnow(), row["id"]))
                    db.commit()
        finally:
            db.close()
        return Response(status_code=200, headers={"Cache-Control": "no-store"})  # RFC 7009: 200 even if unknown

    return router


# Hash of a random password: used to spend the same time on unknown user names.
_DUMMY_HASH = "scrypt$32768$8$1$" + "00" * 16 + "$" + "00" * 32
