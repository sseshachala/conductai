"""Covering and verification indexes for the adoption metrics (#2682)

GET /guard/metrics/adoption reads a narrow projection of a workspace's events. On wide production rows
(large JSONB) a heap read per section took tens of seconds. These indexes let that read be index-only:

- ix_guard_audit_events_adoption_cover: (workspace_id, ts) with the columns the projection needs.
- ix_guard_audit_events_verification_marker: ids of rows carrying the routing_meta verification marker,
  so synthetic rows are found without detoasting routing_meta on every row.

CONCURRENTLY + IF NOT EXISTS (same pattern as 0168).

Revision ID: 0185
Revises: 0184
Create Date: 2026-12-18
"""
from __future__ import annotations

from alembic import op

revision = "0185"
down_revision = "0184"
branch_labels = None
depends_on = None

_COVER = "ix_guard_audit_events_adoption_cover"
_MARKER = "ix_guard_audit_events_verification_marker"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS " + _COVER + " ON guard_audit_events "
            "(workspace_id, ts) INCLUDE (id, agent_identity_id, clerk_user_id, ai_tool, source, decision, "
            "hook_session_id, rule_id, lifecycle_state, execution_status, duration_ms)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS " + _MARKER + " ON guard_audit_events "
            "(workspace_id, id) WHERE routing_meta ? 'verification'"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS " + _MARKER)
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS " + _COVER)
