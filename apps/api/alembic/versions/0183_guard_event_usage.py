"""guard_event_usage: append-only usage records for sealed audit events (#2837)

Hook usage used to be written onto the sealed guard_audit_events row, which
changed its hashed columns and broke chain verification for every non-tail row.
Usage is now inserted here (one row per event, never updated) and readers fold
it onto the event. Additive: no existing table changes. Downgrade drops the
table and its usage records; pre-existing events keep any usage already written.

Revision ID: 0183
Revises: 0182
Create Date: 2026-12-17
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0183"
down_revision = "0182"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guard_event_usage",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_entry_hash", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tokens_before", sa.Integer(), nullable=True),
        sa.Column("tokens_after", sa.Integer(), nullable=True),
        sa.Column("tokens_saved", sa.Integer(), nullable=True),
        sa.Column("cost_usd_before", sa.Float(), nullable=True),
        sa.Column("cost_usd_after", sa.Float(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("execution_status", sa.String(length=20), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("blast_radius", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("usage_source", sa.String(length=20), nullable=True),
        sa.Column("usage_status", sa.String(length=20), nullable=True),
        sa.Column("previous_usage_hash", sa.String(length=64), nullable=True),
        sa.Column("usage_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_guard_event_usage"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"],
                                name="fk_guard_event_usage_workspace_id", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["guard_audit_events.id"],
                                name="fk_guard_event_usage_event_id", ondelete="CASCADE"),
        sa.UniqueConstraint("event_id", name="uq_guard_event_usage_event_id"),
    )
    op.create_index("ix_guard_event_usage_ws_recorded", "guard_event_usage", ["workspace_id", "recorded_at"])
    op.execute("ALTER TABLE guard_event_usage ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE guard_event_usage FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY guard_event_usage_workspace ON guard_event_usage "
        "USING (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid) "
        "WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid)"
    )


def downgrade() -> None:
    op.drop_index("ix_guard_event_usage_ws_recorded", table_name="guard_event_usage")
    op.drop_table("guard_event_usage")
