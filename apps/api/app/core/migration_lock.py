"""Serialize API/Gateway startup migrations against their shared database.

A booting service that finds the lock held waits (bounded, with backoff) and
then proceeds; Alembic sees the schema already at head and exits quickly.
Timeout still fails loudly.
"""
import logging
import os
import time
from contextlib import contextmanager

from sqlalchemy import text

from app.core.migration_lock_constants import (
    DEFAULT_WAIT_SECONDS,
    LOCK_ID,
    LOCK_NAMESPACE,
    POLL_BACKOFF_FACTOR,
    POLL_INITIAL_SECONDS,
    POLL_MAX_SECONDS,
    WAIT_ENV_VAR,
    WAIT_LOG_INTERVAL_SECONDS,
)

logger = logging.getLogger("conduct.migration_lock")


def resolve_wait_seconds() -> float:
    raw = os.environ.get(WAIT_ENV_VAR)
    if raw is None or not raw.strip():
        return DEFAULT_WAIT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("migration_lock_invalid_wait", extra={"env_var": WAIT_ENV_VAR})
        return DEFAULT_WAIT_SECONDS
    return max(value, 0.0)


@contextmanager
def migration_lock(connection, *, timeout_seconds=None):
    if timeout_seconds is None:
        timeout_seconds = resolve_wait_seconds()
    started = time.monotonic()
    deadline = started + timeout_seconds
    delay = POLL_INITIAL_SECONDS
    last_log = None
    acquired = False
    try:
        while not acquired:
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:namespace, :key)"),
                {"namespace": LOCK_NAMESPACE, "key": LOCK_ID},
            ).scalar_one()
            # The lock is session-scoped. End SQLAlchemy's implicit transaction
            # before Alembic opens the migration transaction and reads its head.
            connection.commit()
            now = time.monotonic()
            if acquired:
                logger.info(
                    "migration_lock_acquired",
                    extra={"waited_seconds": round(now - started, 2)},
                )
                break
            if now >= deadline:
                logger.error(
                    "migration_lock_timeout",
                    extra={"waited_seconds": round(now - started, 2), "timeout_seconds": timeout_seconds},
                )
                raise RuntimeError(
                    "Another Conduct schema migration is running; "
                    f"gave up after {timeout_seconds:.0f}s waiting for the migration lock"
                )
            if last_log is None or now - last_log >= WAIT_LOG_INTERVAL_SECONDS:
                logger.info(
                    "migration_lock_waiting",
                    extra={"waited_seconds": round(now - started, 2), "timeout_seconds": timeout_seconds},
                )
                last_log = now
            time.sleep(min(delay, max(deadline - now, 0.0)))
            delay = min(delay * POLL_BACKOFF_FACTOR, POLL_MAX_SECONDS)
        yield
    finally:
        if acquired:
            connection.rollback()
            connection.execute(
                text("SELECT pg_advisory_unlock(:namespace, :key)"),
                {"namespace": LOCK_NAMESPACE, "key": LOCK_ID},
            )
            connection.commit()
