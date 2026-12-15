"""Configuration from environment variables (optionally loaded from a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: str | os.PathLike = ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines, '#' comments. Never overrides real env vars."""
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    db_path: str
    log_level: str
    # Public base URL of this server: the OAuth issuer and the MCP resource URL are built from it.
    # Example: https://my-laptop.example.ts.net  (no trailing slash)
    public_url: str


def get_settings() -> Settings:
    load_dotenv()
    return Settings(
        db_path=os.environ.get("TODO_DB_PATH", str(Path("data") / "todo.db")),
        log_level=os.environ.get("TODO_LOG_LEVEL", "info"),
        public_url=os.environ.get("TODO_PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/"),
    )
