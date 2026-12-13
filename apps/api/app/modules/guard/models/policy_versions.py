"""Reviewed Guard policy versions and per-client sync state (#2687 slice 3).

``GuardPolicyVersion`` rows are immutable snapshots of the policy inputs
(resolved pack rules, enabled custom rules, overrides) for one workspace.
Nothing UPDATEs or DELETEs them from application code. The highest
``version`` is the published policy the evaluator enforces; a rollback is a
new version that copies an older snapshot.

``GuardPolicySyncState`` records, per hook client, which effective policy the
server last served it, so the UI can flag clients running an older version.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class GuardPolicyVersion(Base):
    __tablename__ = "guard_policy_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE", name="fk_guard_policy_versions_workspace"),
        nullable=False,
    )
    version = Column(Integer, nullable=False)
    snapshot = Column(JSONB, nullable=False)
    content_hash = Column(String(64), nullable=False)
    source = Column(String(16), nullable=False)          # publish | rollback
    based_on_version = Column(Integer, nullable=True)    # published version this one replaced
    rolled_back_from = Column(Integer, nullable=True)    # rollback: version whose snapshot was copied
    diff_summary = Column(JSONB, nullable=False)
    note = Column(Text, nullable=True)                   # secret-redacted
    published_by = Column(String(255), nullable=False)   # Clerk user id
    published_by_email = Column(String(255), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "version", name="uq_guard_policy_versions_ws_version"),
        CheckConstraint("version > 0", name="ck_guard_policy_versions_positive"),
        CheckConstraint("source IN ('publish', 'rollback')", name="ck_guard_policy_versions_source"),
    )


class GuardPolicySyncState(Base):
    __tablename__ = "guard_policy_sync_state"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE", name="fk_guard_policy_sync_state_workspace"),
        nullable=False,
    )
    client_key = Column(String(128), nullable=False)     # agent identity id or credential fingerprint
    client_kind = Column(String(32), nullable=False)     # hook
    label = Column(String(255), nullable=True)
    agent_identity_id = Column(String(36), nullable=True)
    policy_version = Column(Integer, nullable=True)      # published version served; NULL in direct mode
    policy_hash = Column(Text, nullable=False)           # effective agent policy hash served
    synced_at = Column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "client_key", name="uq_guard_policy_sync_state_client"),
    )
