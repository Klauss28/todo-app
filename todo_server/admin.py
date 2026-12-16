"""Admin CLI (runs on the server, talks to the database directly).

    python -m todo_server.admin create-token klaus --label laptop
    python -m todo_server.admin list-tokens
    python -m todo_server.admin revoke-token 3
    python -m todo_server.admin set-password klaus      (OAuth sign-in page)
    python -m todo_server.admin list-oauth
    python -m todo_server.admin revoke-oauth <client_id>
"""

from __future__ import annotations

import argparse
import sys

from .config import get_settings
from .db import connect, init_db, utcnow
from .security import create_token, set_password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="todo-admin", description="Server-side admin for the Todo API")
    parser.add_argument("--db", help="SQLite file (default: $TODO_DB_PATH or data/todo.db in the project folder)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("create-token", help="Create an API token for a user (creates the user if new)")
    p.add_argument("user")
    p.add_argument("--label", default="default", help="Which device/client this token is for")
    sub.add_parser("list-tokens", help="List tokens (never shows the secret)")
    p = sub.add_parser("revoke-token", help="Revoke a token by id")
    p.add_argument("token_id", type=int)
    p = sub.add_parser("set-password", help="Set the password for the OAuth sign-in page (asked, not echoed)")
    p.add_argument("user")
    sub.add_parser("list-oauth", help="List OAuth clients and active sign-ins")
    p = sub.add_parser("revoke-oauth", help="Sign out every OAuth login of a client (by client_id)")
    p.add_argument("client_id")

    args = parser.parse_args(argv)
    db_path = args.db or get_settings().db_path
    init_db(db_path)
    conn = connect(db_path)
    try:
        if args.cmd == "create-token":
            token = create_token(conn, args.user, args.label)
            print(f"Token for user '{args.user}' ({args.label}). Shown once, store it safely:")
            print(token)
        elif args.cmd == "list-tokens":
            rows = conn.execute(
                "SELECT t.id, u.name, t.label, t.token_prefix, t.created_at, t.last_used_at, t.revoked_at"
                " FROM api_tokens t JOIN users u ON u.id = t.user_id ORDER BY t.id").fetchall()
            print(f"{'ID':>3}  {'USER':<12} {'LABEL':<12} {'PREFIX':<10} {'LAST USED':<28} STATUS")
            for r in rows:
                state = "revoked" if r["revoked_at"] else "active"
                print(f"{r['id']:>3}  {r['name']:<12} {r['label']:<12} {r['token_prefix']:<10} "
                      f"{r['last_used_at'] or '-':<28} {state}")
        elif args.cmd == "revoke-token":
            cur = conn.execute("UPDATE api_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                               (utcnow(), args.token_id))
            conn.commit()
            if cur.rowcount == 0:
                print("No active token with that id", file=sys.stderr)
                return 1
            print(f"Revoked token {args.token_id}")
        elif args.cmd == "set-password":
            import getpass
            pw = getpass.getpass(f"New password for '{args.user}': ")
            if len(pw) < 12:
                print("Use at least 12 characters.", file=sys.stderr)
                return 1
            if getpass.getpass("Repeat it: ") != pw:
                print("The two entries differ.", file=sys.stderr)
                return 1
            set_password(conn, args.user, pw)
            print(f"Password set for '{args.user}'. Sign in at /oauth/authorize (the web app's Sign in button).")
        elif args.cmd == "list-oauth":
            now = utcnow()
            for c in conn.execute("SELECT client_id, client_name, created_at, revoked_at FROM oauth_clients"
                                  " ORDER BY id").fetchall():
                n = conn.execute("SELECT COUNT(DISTINCT family_id) FROM oauth_tokens WHERE client_id = ? AND"
                                 " kind = 'refresh' AND revoked_at IS NULL AND used_at IS NULL AND expires_at > ?",
                                 (c["client_id"], now)).fetchone()[0]
                print(f"{c['client_id']:<28} {c['client_name'][:30]:<30} sign-ins: {n}"
                      f"{'  (revoked)' if c['revoked_at'] else ''}")
            n = conn.execute("SELECT COUNT(DISTINCT family_id) FROM oauth_tokens WHERE client_id = 'todo-web' AND"
                             " kind = 'refresh' AND revoked_at IS NULL AND used_at IS NULL AND expires_at > ?",
                             (now,)).fetchone()[0]
            print(f"{'todo-web':<28} {'To-Do web app (built in)':<30} sign-ins: {n}")
        elif args.cmd == "revoke-oauth":
            cur = conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE client_id = ? AND revoked_at IS NULL",
                               (utcnow(), args.client_id))
            conn.execute("UPDATE oauth_clients SET revoked_at = ? WHERE client_id = ? AND revoked_at IS NULL",
                         (utcnow(), args.client_id))
            conn.commit()
            print(f"Revoked {cur.rowcount} token(s) of {args.client_id}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
