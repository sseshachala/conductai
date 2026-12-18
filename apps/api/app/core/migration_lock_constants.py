"""Constants for the startup schema-migration advisory lock."""

# Stable PostgreSQL advisory-lock namespace for Conduct schema migrations.
LOCK_NAMESPACE = 1129270852
LOCK_ID = 1

# API and gateway both run `alembic upgrade head` on boot from the same image.
# The loser of the race must wait out the winner's migration (which may include
# CREATE INDEX CONCURRENTLY on large tables) rather than fail the deploy.
# Keep below Render's port-binding window (about 15 minutes) so a genuinely
# stuck migration still fails loudly instead of hanging until the platform kills it.
DEFAULT_WAIT_SECONDS = 600.0
WAIT_ENV_VAR = "MIGRATION_LOCK_WAIT_SECONDS"

POLL_INITIAL_SECONDS = 0.1
POLL_MAX_SECONDS = 5.0
POLL_BACKOFF_FACTOR = 2.0
WAIT_LOG_INTERVAL_SECONDS = 15.0
