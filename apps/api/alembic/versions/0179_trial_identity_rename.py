"""rename the trial agent identity to "Trial" (trial length is now 14 days)

Data-only migration, no schema change. The trial identity was named
"Trial (7 days)" and that name is the lookup key used by trial_seed,
trial_upstream, trial_teardown and the trial spend alert. The trial length
moved to 14 days, so the name no longer carries a length. Existing trials
keep their current expires_at: only new trials get 14 days.

Revision ID: 0179
Revises: 0178
Create Date: 2026-12-12
"""
from alembic import op

revision = "0179"
down_revision = "0178"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE agent_identities SET name = 'Trial' "
        "WHERE source = 'conduct_trial' AND name = 'Trial (7 days)'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE agent_identities SET name = 'Trial (7 days)' "
        "WHERE source = 'conduct_trial' AND name = 'Trial'"
    )
