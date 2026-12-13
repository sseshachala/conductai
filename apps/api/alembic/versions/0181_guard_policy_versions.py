"""reviewed Guard policy versions, client sync state, publish permission (#2687)

Adds ``guard_policy_versions`` (immutable published snapshots, one row per
publish or rollback) and ``guard_policy_sync_state`` (which effective policy
each hook client was last served). Seeds ``guard.policies.publish`` for the
admin and security system roles.

Existing workspaces have no version rows and keep direct mode (edits take
effect immediately) until someone publishes their first version.

Revision ID: 0181
Revises: 0180
Create Date: 2026-12-12
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0181"
down_revision = "0180"
branch_labels = None
depends_on = None

_PERMISSION = "guard.policies.publish"
_DESCRIPTION = "Publish and roll back reviewed Guard policy versions"
_ROLES = ("admin", "security")

_INSERT_PERMISSION = sa.text(
    "INSERT INTO permissions (name, description) VALUES (:name, :description) "
    "ON CONFLICT (name) DO NOTHING"
)
_GRANT = sa.text(
    "INSERT INTO role_permissions (role_id, permission_id) "
    "SELECT r.id, p.id FROM roles r, permissions p "
    "WHERE r.name = :role AND r.workspace_id IS NULL AND p.name = :name "
    "ON CONFLICT DO NOTHING"
)
_REVOKE = sa.text(
    "DELETE FROM role_permissions WHERE permission_id IN "
    "(SELECT id FROM permissions WHERE name = :name)"
)
_DELETE_PERMISSION = sa.text("DELETE FROM permissions WHERE name = :name")


def _fk(name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], name=name, ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "guard_policy_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("based_on_version", sa.Integer(), nullable=True),
        sa.Column("rolled_back_from", sa.Integer(), nullable=True),
        sa.Column("diff_summary", postgresql.JSONB(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("published_by", sa.String(255), nullable=False),
        sa.Column("published_by_email", sa.String(255), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        _fk("fk_guard_policy_versions_workspace"),
        sa.UniqueConstraint("workspace_id", "version", name="uq_guard_policy_versions_ws_version"),
        sa.CheckConstraint("version > 0", name="ck_guard_policy_versions_positive"),
        sa.CheckConstraint("source IN ('publish', 'rollback')", name="ck_guard_policy_versions_source"),
    )
    op.create_table(
        "guard_policy_sync_state",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_key", sa.String(128), nullable=False),
        sa.Column("client_kind", sa.String(32), nullable=False),
        sa.Column("label", sa.String(255), nullable=True),
        sa.Column("agent_identity_id", sa.String(36), nullable=True),
        sa.Column("policy_version", sa.Integer(), nullable=True),
        sa.Column("policy_hash", sa.Text(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        _fk("fk_guard_policy_sync_state_workspace"),
        sa.UniqueConstraint("workspace_id", "client_key", name="uq_guard_policy_sync_state_client"),
    )
    bind = op.get_bind()
    bind.execute(_INSERT_PERMISSION, {"name": _PERMISSION, "description": _DESCRIPTION})
    for role in _ROLES:
        bind.execute(_GRANT, {"role": role, "name": _PERMISSION})


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(_REVOKE, {"name": _PERMISSION})
    bind.execute(_DELETE_PERMISSION, {"name": _PERMISSION})
    op.drop_table("guard_policy_sync_state")
    op.drop_table("guard_policy_versions")
