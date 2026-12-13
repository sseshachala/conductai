"""bind Guard approvals to actor, action hash, policy version; single use (#2687)

Adds the binding and lifecycle columns used by ``approval_binding``:
requester_actor, action_hash, policy_version, consumed_at and the revoke
audit columns, plus a partial lookup index for unconsumed bound rows. The
status check gains the terminal ``revoked`` state, and a new check keeps
``consumed_at`` on approved rows only.
Existing rows keep NULL bindings and therefore can never be consumed by a
hook, MCP or Lens retry; workflow approvals keep resuming their run.

Revision ID: 0180
Revises: 0179
Create Date: 2026-12-12
"""
import sqlalchemy as sa
from alembic import op

revision = "0180"
down_revision = "0179"
branch_labels = None
depends_on = None

_TABLE = "guard_approval_requests"
_INDEX = "idx_guard_approvals_binding"
_STATUS_CK = "ck_guard_approval_status"
_CONSUMED_CK = "ck_guard_approval_consumed_approved"
_STATUSES_OLD = "status IN ('pending', 'approved', 'rejected', 'timed_out')"
_STATUSES_NEW = "status IN ('pending', 'approved', 'rejected', 'timed_out', 'revoked')"
_COLUMNS = (
    ("requester_actor", sa.String(255)),
    ("action_hash", sa.String(64)),
    ("policy_version", sa.Text()),
    ("consumed_at", sa.DateTime(timezone=True)),
    ("revoked_at", sa.DateTime(timezone=True)),
    ("revoked_by_email", sa.String(255)),
    ("revoked_by_user_id", sa.String(255)),
    ("revoked_reason", sa.Text()),
)


def upgrade() -> None:
    for name, type_ in _COLUMNS:
        op.add_column(_TABLE, sa.Column(name, type_, nullable=True))
    op.create_index(
        _INDEX, _TABLE,
        ["workspace_id", "requester_actor", "action_hash", "created_at"],
        postgresql_where=sa.text("action_hash IS NOT NULL AND consumed_at IS NULL"),
    )
    op.drop_constraint(_STATUS_CK, _TABLE, type_="check")
    op.create_check_constraint(_STATUS_CK, _TABLE, _STATUSES_NEW)
    op.create_check_constraint(_CONSUMED_CK, _TABLE, "consumed_at IS NULL OR status = 'approved'")


def downgrade() -> None:
    op.drop_constraint(_CONSUMED_CK, _TABLE, type_="check")
    # Revoked rows would be unknown to the previous code; keep them terminal.
    table = sa.table(_TABLE, sa.column("status", sa.String))
    op.execute(table.update().where(table.c.status == "revoked").values(status="rejected"))
    op.drop_constraint(_STATUS_CK, _TABLE, type_="check")
    op.create_check_constraint(_STATUS_CK, _TABLE, _STATUSES_OLD)
    op.drop_index(_INDEX, table_name=_TABLE)
    for name, _type in reversed(_COLUMNS):
        op.drop_column(_TABLE, name)
