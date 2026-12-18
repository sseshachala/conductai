"""Daily rollup aggregation and writer for the adoption metrics (#2682).

``daily_select`` is the single definition of the daily aggregate: the writer stores it for closed days and
the reader recomputes it from raw events for today's partial day, so both paths share one set of rules.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import sqlalchemy as sa

from app.modules.guard.adoption_metrics_constants import (
    ENFORCED_DECISIONS, ERROR_DECISION, FAILED_LIFECYCLE_STATES, OVERRIDE_DECISION, UNATTRIBUTED_ACTOR,
    UNAVAILABLE_RULE_ID,
)
from app.modules.guard.adoption_metrics_scan import scan_cte
from app.modules.guard.adoption_metrics_util import utc_day
from app.modules.guard.models import GuardAdoptionDaily, GuardAdoptionUserDaily

DAILY = GuardAdoptionDaily.__table__
USER_DAILY = GuardAdoptionUserDaily.__table__
DAILY_NAMES = ("day", "actor", "ai_tool", "source", "live_events", "synthetic_events", "error_events",
               "override_events", "gated_events", "timeout_events", "unavailable_blocks", "lifecycle_rows",
               "lifecycle_failed", "first_enforced_at", "first_block_at", "first_verified_at")
USER_DAILY_NAMES = ("day", "clerk_user_id", "installed", "protected")
_f = sa.func


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def daily_select(scan: sa.CTE, workspace_id=None) -> sa.Select:
    """Aggregate a scan projection to (day, actor, ai_tool, source) rows, columns in DAILY_NAMES order.

    With ``workspace_id`` the workspace is prepended as the first column (for INSERT ... SELECT).
    """
    s = scan.c
    live = sa.and_(~s.synthetic, s.decision.in_(ENFORCED_DECISIONS))
    real = ~s.synthetic
    day = utc_day(s.ts)
    actor = _f.coalesce(s.actor, UNATTRIBUTED_ACTOR)
    lead = [] if workspace_id is None else [sa.literal(workspace_id, DAILY.c.workspace_id.type).label("workspace_id")]
    return (sa.select(
        *lead, day.label("day"), actor.label("actor"), s.ai_tool, s.source,
        _f.count().filter(live).label("live_events"),
        _f.count().filter(s.synthetic).label("synthetic_events"),
        _f.count().filter(sa.and_(real, s.decision == ERROR_DECISION)).label("error_events"),
        _f.count().filter(sa.and_(real, s.decision == OVERRIDE_DECISION)).label("override_events"),
        _f.count().filter(sa.and_(real, s.decision.in_(("blocked", "approved", "rejected")))).label("gated_events"),
        _f.count().filter(sa.and_(real, s.execution_status == "timeout")).label("timeout_events"),
        _f.count().filter(sa.and_(real, s.rule_id == UNAVAILABLE_RULE_ID)).label("unavailable_blocks"),
        _f.count().filter(sa.and_(real, s.lifecycle_state.is_not(None))).label("lifecycle_rows"),
        _f.count().filter(sa.and_(real, s.lifecycle_state.in_(FAILED_LIFECYCLE_STATES))).label("lifecycle_failed"),
        _f.min(s.ts).filter(live).label("first_enforced_at"),
        _f.min(s.ts).filter(sa.and_(real, s.decision == "blocked")).label("first_block_at"),
        _f.min(s.ts).filter(sa.and_(s.synthetic, s.decision.in_(ENFORCED_DECISIONS))).label("first_verified_at"),
    ).group_by(day, actor, s.ai_tool, s.source))


def user_daily_select(scan: sa.CTE, workspace_id=None) -> sa.Select:
    s = scan.c
    lead = [] if workspace_id is None else [sa.literal(workspace_id, USER_DAILY.c.workspace_id.type).label("workspace_id")]
    live = sa.and_(~s.synthetic, s.decision.in_(ENFORCED_DECISIONS))
    return (sa.select(*lead, utc_day(s.ts).label("day"), s.clerk_user_id,
                      _f.bool_or(sa.and_(s.decision != "verify_run", s.source == "hook")).label("installed"),
                      _f.bool_or(live).label("protected"))
            .where(s.clerk_user_id.is_not(None)).group_by(utc_day(s.ts), s.clerk_user_id))


def finalize_day(db, workspace_id, day: date) -> None:
    """(Re)derive one closed UTC day from raw events. Idempotent: delete then insert in the caller's transaction."""
    start, end = day_bounds(day)
    scan = scan_cte(workspace_id, start, end, from_ts=start)
    db.execute(sa.delete(DAILY).where(DAILY.c.workspace_id == workspace_id, DAILY.c.day == day))
    db.execute(sa.delete(USER_DAILY).where(USER_DAILY.c.workspace_id == workspace_id, USER_DAILY.c.day == day))
    db.execute(sa.insert(DAILY).from_select(["workspace_id", *DAILY_NAMES], daily_select(scan, workspace_id)))
    db.execute(sa.insert(USER_DAILY).from_select(["workspace_id", *USER_DAILY_NAMES],
                                                 user_daily_select(scan, workspace_id)))
