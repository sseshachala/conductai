"""Schemas for reviewed Guard policy versions (#2687 slice 3)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.guard.policy_publish_constants import NOTE_MAX


class PublishIn(BaseModel):
    base_version: int = Field(..., ge=0, description="Published version the reviewer diffed against (0 = none)")
    draft_hash: str = Field(..., min_length=64, max_length=64, description="draft_hash from the reviewed diff")
    note: str | None = Field(None, max_length=NOTE_MAX)


class RollbackIn(BaseModel):
    base_version: int = Field(..., ge=1, description="Currently published version the caller saw")
    note: str | None = Field(None, max_length=NOTE_MAX)


class VersionOut(BaseModel):
    version: int
    source: Literal["publish", "rollback"]
    based_on_version: int | None = None
    rolled_back_from: int | None = None
    published_by: str
    published_by_email: str | None = None
    published_at: datetime
    note: str | None = None
    content_hash: str
    diff_summary: dict[str, Any] = Field(default_factory=dict)


class VersionDetailOut(VersionOut):
    rules: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class ClientSyncOut(BaseModel):
    client_key: str
    client_kind: str
    label: str | None = None
    owner_email: str | None = None
    policy_version: int | None = None
    policy_hash: str
    synced_at: datetime
    status: Literal["current", "stale"]


class PublishStateOut(BaseModel):
    mode: Literal["direct", "reviewed"]
    published: VersionOut | None = None
    effective_policy_hash: str
    draft_hash: str
    base_version: int
    draft_has_changes: bool
    clients: list[ClientSyncOut]
    stale_clients: int


class DraftDiffOut(BaseModel):
    mode: Literal["direct", "reviewed"]
    base_version: int
    draft_hash: str
    has_changes: bool
    diff: dict[str, Any]


class PublishOut(BaseModel):
    version: VersionOut
    effective_policy_hash: str


class DiscardDraftIn(BaseModel):
    base_version: int
    draft_hash: str


class DiscardDraftOut(BaseModel):
    discarded: dict[str, int]
    matches_published: bool
    remaining_changes: int
