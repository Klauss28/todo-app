"""Pydantic request/response models (these also drive the OpenAPI docs at /docs)."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clean_tags(tags: list[str] | None) -> list[str] | None:
    if tags is None:
        return None
    return sorted({t.strip().lower() for t in tags if t and t.strip()})


COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"


def _clean_icon(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    return v or None


class ListCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    color: str | None = Field(default=None, pattern=COLOR_PATTERN, description="Colour as #rrggbb")
    icon: str | None = Field(default=None, max_length=8, description="Optional emoji or short icon")

    _icon = field_validator("icon")(lambda cls, v: _clean_icon(v))


class ListUpdate(BaseModel):
    """Partial update: send any of name, color, icon. `version` is required. null clears color/icon."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)
    icon: str | None = Field(default=None, max_length=8)
    version: int = Field(description="Version you last saw; stale versions get 409 Conflict.")

    _icon = field_validator("icon")(lambda cls, v: _clean_icon(v))


class ListOut(BaseModel):
    id: int
    name: str
    version: int
    created_at: str
    updated_at: str
    deleted_at: str | None = None
    open_tasks: int = 0
    color: str | None = None
    icon: str | None = None


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=500)
    notes: str = ""
    due_date: date | None = None
    priority: int = Field(default=3, ge=1, le=4, description="1 = most urgent, 4 = least")
    tags: list[str] = []
    list_id: int | None = None
    done: bool = False

    _tags = field_validator("tags")(lambda cls, v: _clean_tags(v))


class TaskUpdate(BaseModel):
    """Partial update. Only fields you send are changed. `version` is required."""

    model_config = ConfigDict(extra="forbid")
    version: int = Field(description="Version you last saw; stale versions get 409 Conflict.")
    title: str | None = Field(default=None, min_length=1, max_length=500)
    notes: str | None = None
    due_date: date | None = None
    priority: int | None = Field(default=None, ge=1, le=4)
    tags: list[str] | None = None
    list_id: int | None = None
    done: bool | None = None

    _tags = field_validator("tags")(lambda cls, v: _clean_tags(v))


class SubtaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=500)
    done: bool = False


class SubtaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=500)
    done: bool | None = None
    position: int | None = Field(default=None, ge=0)


class SubtaskOut(BaseModel):
    id: int
    title: str
    done: bool
    position: int


class TaskOut(BaseModel):
    id: int
    list_id: int | None
    title: str
    notes: str
    due_date: str | None
    priority: int
    tags: list[str]
    done: bool
    version: int
    created_at: str
    updated_at: str
    deleted_at: str | None = None
    completed_at: str | None = None
    subtasks: list[SubtaskOut] = []


class SyncOut(BaseModel):
    server_time: str = Field(description="Pass this as `since` on your next sync call.")
    lists: list[ListOut]
    tasks: list[TaskOut]


class Me(BaseModel):
    user: str
    token_id: int


class Health(BaseModel):
    status: str
    version: str
    database: str
