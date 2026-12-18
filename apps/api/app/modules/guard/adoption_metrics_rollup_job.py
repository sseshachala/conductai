"""Worker job that backfills and finalises the adoption daily rollup (#2682).

Each tick (Redis-locked, one instance) walks active workspaces; per workspace it finalises closed UTC days from
the cursor up to yesterday, at most ROLLUP_MAX_DAYS_PER_TICK days in total per tick (resumable: the cursor is
committed after every day). Once per UTC day, after ROLLUP_NIGHTLY_AFTER_HOUR_UTC, it re-derives the last
ROLLUP_REFINALISE_DAYS closed days so late usage rows are picked up. Finalising a day is idempotent.
Fail-soft: an error in one workspace is logged and the tick moves on.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import SessionLocal
from app.core.workspace_context import set_workspace_rls
from app.modules.guard import adoption_metrics_cache as cache
from app.modules.guard.adoption_metrics_constants import (
    ROLLUP_INITIAL_DELAY_SECONDS, ROLLUP_LOCK_KEY, ROLLUP_LOG_EVENT, ROLLUP_MAX_DAYS_PER_TICK,
    ROLLUP_NIGHTLY_AFTER_HOUR_UTC, ROLLUP_REFINALISE_DAYS, ROLLUP_TICK_SECONDS,
)
from app.modules.guard.adoption_metrics_prewarm import active_workspaces
from app.modules.guard.adoption_metrics_rollup_read import STATE
from app.modules.guard.adoption_metrics_rollup_write import finalize_day
from app.modules.guard.adoption_metrics_scan import EV

log = structlog.get_logger("app.modules.guard.adoption_metrics")


def _acquire_lock() -> bool:
    try:
        return bool(cache.redis_client().set(ROLLUP_LOCK_KEY, "1", nx=True, ex=ROLLUP_TICK_SECONDS))
    except Exception as exc:  # noqa: BLE001 - without Redis the lock cannot be taken; skip the tick
        log.warning(ROLLUP_LOG_EVENT, outcome="lock_unavailable", error=type(exc).__name__)
        return False


def _save_state(db, workspace_id, **values) -> None:
    values["updated_at"] = sa.func.now()
    stmt = pg_insert(STATE).values(workspace_id=workspace_id, **values)
    db.execute(stmt.on_conflict_do_update(index_elements=[STATE.c.workspace_id], set_=values))
    db.commit()
    set_workspace_rls(db, workspace_id)       # commit ends the transaction and clears SET LOCAL


def _first_day(db, workspace_id) -> date | None:
    first = db.execute(sa.select(sa.func.min(EV.c.ts)).where(EV.c.workspace_id == workspace_id)).scalar()
    return first.astimezone(timezone.utc).date() if first else None


def process_workspace(db, workspace_id, now: datetime, budget: int) -> int:
    """Advance one workspace; returns the number of days finalised (counts against the tick budget)."""
    set_workspace_rls(db, workspace_id)
    today = now.astimezone(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    state = db.execute(sa.select(STATE.c.backfilled_through, STATE.c.refinalized_on)
                       .where(STATE.c.workspace_id == workspace_id)).first()
    through = state.backfilled_through if state else None
    refinalized_on = state.refinalized_on if state else None
    day = through + timedelta(days=1) if through else _first_day(db, workspace_id)
    done = 0
    while day is not None and day <= yesterday and done < budget:
        finalize_day(db, workspace_id, day)
        _save_state(db, workspace_id, backfilled_through=day)
        through, day, done = day, day + timedelta(days=1), done + 1
    caught_up = through is not None and through >= yesterday
    if caught_up and now.hour >= ROLLUP_NIGHTLY_AFTER_HOUR_UTC and refinalized_on != today:
        for back in range(ROLLUP_REFINALISE_DAYS):
            finalize_day(db, workspace_id, yesterday - timedelta(days=back))
        _save_state(db, workspace_id, refinalized_on=today)
        done += ROLLUP_REFINALISE_DAYS
    return done


def rollup_tick(now: datetime | None = None) -> dict:
    """One bounded pass. Never raises."""
    now = now or datetime.now(timezone.utc)
    summary = {"ran": False, "workspaces": 0, "days": 0, "failed": 0}
    if not _acquire_lock():
        log.info(ROLLUP_LOG_EVENT, outcome="skipped_locked")
        return summary
    summary["ran"] = True
    try:
        with SessionLocal() as db:
            workspaces = active_workspaces(db)
    except Exception as exc:  # noqa: BLE001
        log.error(ROLLUP_LOG_EVENT, outcome="list_failed", error=type(exc).__name__)
        return summary
    summary["workspaces"] = len(workspaces)
    for workspace_id in workspaces:
        remaining = ROLLUP_MAX_DAYS_PER_TICK - summary["days"]
        if remaining <= 0:
            break
        started = time.monotonic()
        try:
            with SessionLocal() as db:
                days = process_workspace(db, workspace_id, now, remaining)
            summary["days"] += days
            outcome = "ok"
        except Exception as exc:  # noqa: BLE001 - fail-soft per workspace
            summary["failed"] += 1
            outcome = "error"
            log.error(ROLLUP_LOG_EVENT, workspace_id=workspace_id, outcome=outcome, error=type(exc).__name__)
            days = 0
        log.info(ROLLUP_LOG_EVENT, workspace_id=workspace_id, outcome=outcome, days=days,
                 total_ms=int((time.monotonic() - started) * 1000))
    return summary


def adoption_rollup_loop() -> None:
    """Daemon thread body."""
    log.info(ROLLUP_LOG_EVENT, outcome="started", interval_seconds=ROLLUP_TICK_SECONDS)
    time.sleep(ROLLUP_INITIAL_DELAY_SECONDS)
    while True:
        try:
            rollup_tick()
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            log.error(ROLLUP_LOG_EVENT, outcome="cycle_error", error=type(exc).__name__)
        time.sleep(ROLLUP_TICK_SECONDS)
