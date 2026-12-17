"""per-run spend cap on guard budgets (#2689)

Adds nullable ``guard_spend_budgets.per_run_limit_usd``. NULL keeps today's
behaviour (no per-run cap), so the migration is additive and safe to roll
back: downgrade drops the column and the cap with it.

Revision ID: 0182
Revises: 0181
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "0182"
down_revision = "0181"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guard_spend_budgets", sa.Column("per_run_limit_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("guard_spend_budgets", "per_run_limit_usd")
