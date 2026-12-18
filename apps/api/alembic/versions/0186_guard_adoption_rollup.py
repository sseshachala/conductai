"""Daily rollup tables for the adoption metrics (#2682)

Derived, rebuildable data (finalised per UTC day by a worker job; read only when
GUARD_ADOPTION_ROLLUP_ENABLED is on). Three tables, each with ENABLE + FORCE row level
security and the same workspace policy as guard_event_usage (0183). The DDL is written
out literally, one block per table.

Revision ID: 0186
Revises: 0185
Create Date: 2026-12-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0186"
down_revision = "0185"
branch_labels = None
depends_on = None


def _workspace_id() -> sa.Column:
    return sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False)


def _count(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), nullable=False, server_default=sa.text("0"))


def upgrade() -> None:
    op.create_table(
        "guard_adoption_daily",
        _workspace_id(),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("ai_tool", sa.String(length=50), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        _count("live_events"),
        _count("synthetic_events"),
        _count("error_events"),
        _count("override_events"),
        _count("gated_events"),
        _count("timeout_events"),
        _count("unavailable_blocks"),
        _count("lifecycle_rows"),
        _count("lifecycle_failed"),
        sa.Column("first_enforced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_block_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("workspace_id", "day", "actor", "ai_tool", "source", name="pk_guard_adoption_daily"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"],
                                name="fk_guard_adoption_daily_workspace_id", ondelete="CASCADE"),
    )
    op.execute("ALTER TABLE guard_adoption_daily ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE guard_adoption_daily FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY guard_adoption_daily_workspace ON guard_adoption_daily "
        "USING (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid) "
        "WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid)"
    )

    op.create_table(
        "guard_adoption_user_daily",
        _workspace_id(),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("clerk_user_id", sa.Text(), nullable=False),
        sa.Column("installed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("protected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.PrimaryKeyConstraint("workspace_id", "day", "clerk_user_id", name="pk_guard_adoption_user_daily"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"],
                                name="fk_guard_adoption_user_daily_workspace_id", ondelete="CASCADE"),
    )
    op.execute("ALTER TABLE guard_adoption_user_daily ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE guard_adoption_user_daily FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY guard_adoption_user_daily_workspace ON guard_adoption_user_daily "
        "USING (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid) "
        "WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid)"
    )

    op.create_table(
        "guard_adoption_rollup_state",
        _workspace_id(),
        sa.Column("backfilled_through", sa.Date(), nullable=True),
        sa.Column("refinalized_on", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("workspace_id", name="pk_guard_adoption_rollup_state"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"],
                                name="fk_guard_adoption_rollup_state_workspace_id", ondelete="CASCADE"),
    )
    op.execute("ALTER TABLE guard_adoption_rollup_state ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE guard_adoption_rollup_state FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY guard_adoption_rollup_state_workspace ON guard_adoption_rollup_state "
        "USING (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid) "
        "WITH CHECK (workspace_id = NULLIF(current_setting('app.current_workspace', true), '')::uuid)"
    )


def downgrade() -> None:
    op.drop_table("guard_adoption_rollup_state")
    op.drop_table("guard_adoption_user_daily")
    op.drop_table("guard_adoption_daily")
