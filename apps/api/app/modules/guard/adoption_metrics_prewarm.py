"""Worker job that keeps the adoption-metrics cache warm (#2682).

Every PREWARM_INTERVAL_SECONDS one worker instance (Redis lock) recomputes the cached response for each
workspace with guard events in the last PREWARM_ACTIVE_DAYS, for each of PREWARM_WEEKS, one workspace at a
time with workspace RLS set. Fail-soft: an error in one workspace is logged and the loop moves on.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
import structlog

from app.core.database import SessionLocal
from app.core.workspace_context import set_workspace_rls
from app.modules.guard import adoption_metrics_cache as cache
from app.modules.guard.adoption_metrics import compute_adoption_metrics
from app.modules.guard.adoption_metrics_constants import (
    PREWARM_ACTIVE_DAYS, PREWARM_INITIAL_DELAY_SECONDS, PREWARM_INTERVAL_SECONDS, PREWARM_LOCK_KEY,
    PREWARM_LOG_EVENT, PREWARM_WEEKS,
)
from app.modules.guard.adoption_metrics_scan import EV

log = structlog.get_logger("app.modules.guard.adoption_metrics")


def active_workspaces(db) -> list:
    since = datetime.now(timezone.utc) - timedelta(days=PREWARM_ACTIVE_DAYS)
    rows = db.execute(sa.select(sa.distinct(EV.c.workspace_id)).where(EV.c.ts >= since))
    return sorted(str(r[0]) for r in rows)


def _acquire_lock() -> bool:
    """One instance per interval: the lock simply expires after the interval."""
    try:
        return bool(cache.redis_client().set(PREWARM_LOCK_KEY, "1", nx=True, ex=PREWARM_INTERVAL_SECONDS))
    except Exception as exc:  # noqa: BLE001 - without Redis there is nothing to warm
        log.warning(PREWARM_LOG_EVENT, outcome="lock_unavailable", error=type(exc).__name__)
        return False


def prewarm_workspace(workspace_id: str) -> None:
    """Compute and store every configured window for one workspace (own session, RLS set)."""
    with SessionLocal() as db:
        set_workspace_rls(db, workspace_id)
        for weeks in PREWARM_WEEKS:
            result = compute_adoption_metrics(db, workspace_id, weeks=weeks)
            result["computed_at"] = datetime.now(timezone.utc).isoformat()
            if not cache.put(workspace_id, weeks, result):
                raise RuntimeError("cache store unavailable")
            db.rollback()  # end the read transaction (also resets SET LOCAL)
            set_workspace_rls(db, workspace_id)


def prewarm_once() -> dict:
    """One cycle. Returns counts for logging and tests; never raises."""
    summary = {"ran": False, "workspaces": 0, "ok": 0, "failed": 0}
    if not _acquire_lock():
        log.info(PREWARM_LOG_EVENT, outcome="skipped_locked")
        return summary
    summary["ran"] = True
    try:
        with SessionLocal() as db:
            workspaces = active_workspaces(db)
    except Exception as exc:  # noqa: BLE001
        log.error(PREWARM_LOG_EVENT, outcome="list_failed", error=type(exc).__name__)
        return summary
    summary["workspaces"] = len(workspaces)
    for workspace_id in workspaces:
        started = time.monotonic()
        try:
            prewarm_workspace(workspace_id)
            outcome = "ok"
            summary["ok"] += 1
        except Exception as exc:  # noqa: BLE001 - fail-soft per workspace
            outcome = "error"
            summary["failed"] += 1
            log.error(PREWARM_LOG_EVENT, workspace_id=workspace_id, outcome=outcome, error=type(exc).__name__)
        log.info(PREWARM_LOG_EVENT, workspace_id=workspace_id, outcome=outcome, weeks=list(PREWARM_WEEKS),
                 total_ms=int((time.monotonic() - started) * 1000))
    return summary


def adoption_prewarm_loop() -> None:
    """Daemon thread body: first run shortly after start, then every interval."""
    log.info(PREWARM_LOG_EVENT, outcome="started", interval_seconds=PREWARM_INTERVAL_SECONDS)
    time.sleep(PREWARM_INITIAL_DELAY_SECONDS)
    while True:
        try:
            prewarm_once()
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            log.error(PREWARM_LOG_EVENT, outcome="cycle_error", error=type(exc).__name__)
        time.sleep(PREWARM_INTERVAL_SECONDS)
