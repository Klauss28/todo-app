"""Remote MCP endpoint (streamable HTTP at /mcp) protected by the server's own OAuth 2.1.

claude.ai connects as an MCP client: it reads /.well-known/oauth-protected-resource/mcp, registers
itself (/oauth/register), sends Klaus through /oauth/authorize, and then calls /mcp with a Bearer token.
Each tool call goes to the REST API in-process with that same token, so the API's scope checks apply.
Classic API tokens (todo_...) are accepted too, e.g. for Claude Code with a header.
"""
from __future__ import annotations

from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings

from todo_mcp.server import Api, TodoError, build_mcp

from .db import connect
from .oauth import ACCESS_PREFIX, SCOPES, lookup_access_token
from .security import lookup_token


class DbTokenVerifier:
    def __init__(self, db_path: str, public_url: str):
        self.db_path, self.public_url = db_path, public_url

    async def verify_token(self, token: str) -> AccessToken | None:
        conn = connect(self.db_path)
        try:
            if token.startswith(ACCESS_PREFIX):
                row = lookup_access_token(conn, token)
                if row is None:
                    return None
                # Audience check (RFC 8707): a token bound to a resource must be bound to us.
                if row["resource"] and not row["resource"].startswith(self.public_url):
                    return None
                exp = int(__import__("datetime").datetime.strptime(
                    row["expires_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(
                    tzinfo=__import__("datetime").timezone.utc).timestamp())
                return AccessToken(token=token, client_id=row["client_id"], scopes=row["scope"].split(),
                                   expires_at=exp, resource=row["resource"], subject=row["user_name"])
            row = lookup_token(conn, token)
            if row is None:
                return None
            return AccessToken(token=token, client_id="api-token", scopes=list(SCOPES), subject=row["user_name"])
        finally:
            conn.close()


def mount_mcp(app: FastAPI, public_url: str):
    """Build the MCP app, mount it at the root (it serves /mcp and its metadata). Returns its session manager."""
    internal = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://todo.internal",
                                 timeout=30)

    def get_api() -> Api:
        tok = get_access_token()
        if tok is None:
            raise TodoError("Not signed in.")
        return Api(internal, tok.token)

    host = urlsplit(public_url).netloc
    mcp, _ = build_mcp(
        get_api,
        token_verifier=DbTokenVerifier(app.state.db_path, public_url),
        auth=AuthSettings(issuer_url=public_url, resource_server_url=public_url + "/mcp",
                          required_scopes=["todo:read"], validate_token_resource=False),
    )
    sub = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, "127.0.0.1:*", "localhost:*", "testserver", "todo.internal"],
            allowed_origins=[public_url, "https://claude.ai", "http://127.0.0.1:*", "http://localhost:*"],
        ),
    )
    app.mount("/", sub)  # added last, so all FastAPI routes keep priority
    return mcp.session_manager
