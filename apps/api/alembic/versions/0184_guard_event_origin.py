"""guard_audit_events origin columns + guard_config.capture_client_ip

Adds nullable client_ip / device_id / client_version to guard_audit_events and
named indexes on (workspace_id, hostname) and (workspace_id, device_id). These
columns are outside the audit hash chain (hash v3 is unchanged), so adding them
never invalidates a sealed row. guard_config.capture_client_ip defaults on.
Additive; downgrade drops the columns and the data in them.

Revision ID: 0184
Revises: 0183
Create Date: 2026-12-17
"""
import sqlalchemy as sa
from alembic import op

revision = "0184"
down_revision = "0183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guard_audit_events", sa.Column("client_ip", sa.String(length=64), nullable=True))
    op.add_column("guard_audit_events", sa.Column("device_id", sa.String(length=64), nullable=True))
    op.add_column("guard_audit_events", sa.Column("client_version", sa.String(length=64), nullable=True))
    op.create_index("ix_guard_audit_events_ws_hostname", "guard_audit_events", ["workspace_id", "hostname"])
    op.create_index("ix_guard_audit_events_ws_device", "guard_audit_events", ["workspace_id", "device_id"])
    op.add_column("guard_config", sa.Column(
        "capture_client_ip", sa.Boolean(), nullable=False, server_default=sa.text("true")))


def downgrade() -> None:
    op.drop_column("guard_config", "capture_client_ip")
    op.drop_index("ix_guard_audit_events_ws_device", table_name="guard_audit_events")
    op.drop_index("ix_guard_audit_events_ws_hostname", table_name="guard_audit_events")
    op.drop_column("guard_audit_events", "client_version")
    op.drop_column("guard_audit_events", "device_id")
    op.drop_column("guard_audit_events", "client_ip")
