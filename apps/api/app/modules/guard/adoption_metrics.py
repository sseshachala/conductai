"""Adoption, retention and protected-agent metrics (#2682).

Read-only, metadata-only: counts and percentiles over existing audit rows. No
identifiers, emails or content leave this module. Definitions live in
docs/reference/adoption-metrics.md; constants in adoption_metrics_constants.py.

All SQL is built with SQLAlchemy Core over the narrow projection in adoption_metrics_scan.py; there is
no string-built SQL. Each section logs its wall time (ms) and result size, never workspace data.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
import structlog
from sqlalchemy.orm import Session

from app.modules.guard.adoption_metrics_constants import (
    ADOPTION_SECTION_LOG_EVENT, DECISION_SAMPLE_LIMIT, DEFAULT_WEEKS, ENFORCED_DECISIONS, ERROR_DECISION,
    FAILED_LIFECYCLE_STATES, FALSE_POSITIVE_REASON, MAX_WEEKS, METRICS_VERSION, OVERRIDE_DECISION,
    RETENTION_DAYS, SAMPLE_BUCKETS, UNAVAILABLE_RULE_ID,
)
from app.core.config import settings
from app.modules.guard import adoption_metrics_rollup_read as rollup
from app.modules.guard.adoption_metrics_rollup_read import rollup_ready
from app.modules.guard.adoption_metrics_util import iso, rate, utc_day, week_start
from app.modules.guard.adoption_metrics_scan import (
    CONFIG, EV, INBOX, MEMBERS, WORKSPACES, decision_ms_expr, scan_cte,
)

log = structlog.get_logger("app.modules.guard.adoption_metrics")
_f = sa.func


_week_start, _iso, _rate = week_start, iso, rate


def _week(ts):
    return _f.date_trunc("week", _f.timezone("UTC", ts))


class _Ctx:
    """Window, workspace and the shared per-request scan for one computation."""

    def __init__(self, ws, since, until):
        self.ws, self.since, self.until = ws, since, until
        self.s = scan_cte(ws, since, until).c
        self.live = sa.and_(~self.s.synthetic, self.s.decision.in_(ENFORCED_DECISIONS))
        self.window = sa.and_(self.s.ts >= since, self.s.ts < until)


def _weekly_active(db: Session, x: _Ctx) -> list[dict]:
    s = x.s
    agent = sa.distinct(sa.tuple_(s.actor, s.ai_tool))
    wk = _week(s.ts)
    stmt = (sa.select(
        wk.label("wk"),
        _f.count(agent).filter(sa.and_(x.live, s.actor.is_not(None))).label("protected_agents"),
        _f.count(agent).filter(sa.and_(s.synthetic, s.actor.is_not(None))).label("synthetic_agents"),
        _f.count().filter(sa.and_(x.live, s.actor.is_(None))).label("unattributed_events"))
        .where(x.window).group_by(wk).order_by(wk))
    return [{"week_start": r.wk.date().isoformat(), "protected_agents": r.protected_agents,
             "synthetic_agents": r.synthetic_agents, "unattributed_events": r.unattributed_events}
            for r in db.execute(stmt)]


def _totals(db: Session, x: _Ctx) -> dict:
    """First result, window reliability and approval overrides in one pass."""
    s, in_win = x.s, x.window
    live_win = sa.and_(~s.synthetic, in_win)
    stmt = sa.select(
        _f.min(s.ts).filter(sa.and_(s.synthetic, s.decision.in_(ENFORCED_DECISIONS))).label("first_verified"),
        _f.min(s.ts).filter(x.live).label("first_enforced"),
        _f.min(s.ts).filter(sa.and_(~s.synthetic, s.decision == "blocked")).label("first_block"),
        _f.count().filter(sa.and_(live_win, s.decision.in_(ENFORCED_DECISIONS))).label("enforced"),
        _f.count().filter(sa.and_(live_win, s.decision == ERROR_DECISION)).label("errors"),
        _f.count().filter(sa.and_(live_win, s.lifecycle_state.is_not(None))).label("lifecycle_rows"),
        _f.count().filter(sa.and_(live_win, s.lifecycle_state.in_(FAILED_LIFECYCLE_STATES))).label("lifecycle_failed"),
        _f.count().filter(sa.and_(live_win, s.rule_id == UNAVAILABLE_RULE_ID)).label("unavailable_blocks"),
        _f.count().filter(sa.and_(live_win, s.execution_status == "timeout")).label("timeouts"),
        _f.count().filter(sa.and_(live_win, s.decision == OVERRIDE_DECISION)).label("overrides"),
        _f.count().filter(sa.and_(live_win, s.decision.in_(("blocked", "approved", "rejected")))).label("gated"),
    )
    t = db.execute(stmt).one()
    created = db.execute(sa.select(WORKSPACES.c.created_at).where(WORKSPACES.c.id == x.ws)).scalar()
    mode = db.execute(sa.select(CONFIG.c.fail_mode).where(CONFIG.c.workspace_id == x.ws)).scalar()

    def delta(moment):
        return int((moment - created).total_seconds()) if created and moment else None
    first = {"workspace_created_at": _iso(created), "first_verification_at": _iso(t.first_verified),
             "first_enforced_at": _iso(t.first_enforced), "first_block_at": _iso(t.first_block),
             "seconds_to_first_verification": delta(t.first_verified),
             "seconds_to_first_enforced": delta(t.first_enforced),
             "seconds_to_first_block": delta(t.first_block)}
    reliability = {
        "enforced_decisions": t.enforced, "error_decisions": t.errors,
        "error_rate": _rate(t.errors, t.enforced + t.errors),
        "durable_audit_rows": t.lifecycle_rows, "durable_audit_incomplete": t.lifecycle_failed,
        "durable_audit_incomplete_rate": _rate(t.lifecycle_failed, t.lifecycle_rows),
        "fail_closed_unavailable_blocks": t.unavailable_blocks, "tool_timeouts": t.timeouts,
        "tool_timeout_rate": _rate(t.timeouts, t.enforced), "configured_fail_mode": mode}
    return {"first_result": first, "reliability": reliability, "overrides": t.overrides, "gated": t.gated}


def _funnel(db: Session, x: _Ctx) -> dict:
    """Member funnel: signed up -> installed (any hook event) -> protected (live enforcement)."""
    s = x.s
    members = (sa.select(MEMBERS.c.clerk_user_id)
               .where(MEMBERS.c.workspace_id == x.ws, MEMBERS.c.active).subquery("members"))
    per = (sa.select(s.clerk_user_id,
                     _f.bool_or(sa.and_(s.decision != "verify_run", s.source == "hook")).label("installed"),
                     _f.bool_or(x.live).label("protected"))
           .where(s.clerk_user_id.is_not(None)).group_by(s.clerk_user_id).subquery("per"))
    stmt = (sa.select(sa.select(_f.count()).select_from(members).scalar_subquery().label("signed_up"),
                      _f.count().filter(per.c.installed).label("installed"),
                      _f.count().filter(per.c.protected).label("protected"))
            .select_from(members.outerjoin(per, per.c.clerk_user_id == members.c.clerk_user_id)))
    row = db.execute(stmt).one()
    signed, installed, protected = row.signed_up, row.installed, row.protected
    return {"signed_up": signed, "installed": installed, "protected": protected,
            "signup_to_install": _rate(installed, signed), "install_to_protected": _rate(protected, installed),
            "signup_to_protected": _rate(protected, signed)}


def _retention(db: Session, x: _Ctx) -> dict:
    """Cohort = agents by first live UTC day; retained = active on a UTC day 7 to 13 after it."""
    s = x.s
    day = utc_day(s.ts)
    first_day = _f.min(day).over(partition_by=[s.actor, s.ai_tool]).label("first_day")
    stamped = (sa.select(s.actor, s.ai_tool, day.label("day"), first_day)
               .where(x.live, s.actor.is_not(None)).subquery("stamped"))
    per_agent = (sa.select(stamped.c.first_day, _f.bool_or(sa.and_(
        stamped.c.day >= stamped.c.first_day + RETENTION_DAYS,
        stamped.c.day < stamped.c.first_day + RETENTION_DAYS * 2)).label("retained"))
        .group_by(stamped.c.actor, stamped.c.ai_tool, stamped.c.first_day).subquery("per_agent"))
    mature = per_agent.c.first_day + RETENTION_DAYS * 2 <= x.until.date()
    stmt = sa.select(_f.count().filter(mature).label("cohort"),
                     _f.count().filter(sa.and_(mature, per_agent.c.retained)).label("retained"),
                     _f.count().filter(~mature).label("immature")).select_from(per_agent)
    row = db.execute(stmt).one()
    return {"window_days": RETENTION_DAYS, "mature_cohort_agents": row.cohort,
            "retained_agents": row.retained, "immature_agents_excluded": row.immature,
            "seven_day_retention": _rate(row.retained, row.cohort)}


def _false_positives(db: Session, x: _Ctx, overrides: int, gated: int) -> dict:
    seen = sa.and_(INBOX.c.workspace_id == x.ws, INBOX.c.first_seen_at >= x.since,
                   INBOX.c.first_seen_at < x.until)
    resolved = INBOX.c.status == "resolved"
    row = db.execute(sa.select(
        _f.count().label("findings"),
        _f.count().filter(resolved).label("resolved"),
        _f.count().filter(sa.and_(resolved, INBOX.c.resolved_reason == FALSE_POSITIVE_REASON)).label("fp"),
    ).where(seen)).one()
    return {"findings": row.findings, "resolved": row.resolved, "marked_false_positive": row.fp,
            "false_positive_rate_of_resolved": _rate(row.fp, row.resolved),
            "approved_overrides": overrides, "override_rate_of_gated": _rate(overrides, gated)}


def _percentiles(samples: int, p50, p95) -> dict:
    return {"samples": samples, "p50_ms": round(float(p50), 1) if samples else None,
            "p95_ms": round(float(p95), 1) if samples else None}


def _latency(db: Session, x: _Ctx) -> list[dict]:
    """Per week and source, two separate distributions, never blended.

    - tool_or_model_duration_ms: the tool or model call's own run time (duration_ms), every live event.
    - decision_overhead_ms: Guard's policy evaluation time (routing_meta.decision_ms). It needs the wide
      row, so it is computed over a deterministic hash sample of at most DECISION_SAMPLE_LIMIT live
      events (``sampled`` is true when the window held more than that).
    """
    s = x.s
    live_win = sa.and_(x.live, x.window)
    wk = _week(s.ts)
    tool = db.execute(
        sa.select(wk.label("wk"), s.source, _f.count().label("events"), _f.count(s.duration_ms).label("n"),
                  _f.percentile_cont(0.5).within_group(s.duration_ms).label("p50"),
                  _f.percentile_cont(0.95).within_group(s.duration_ms).label("p95"))
        .where(live_win).group_by(wk, s.source)).fetchall()
    total = sum(r.events for r in tool)
    keep = SAMPLE_BUCKETS if total <= DECISION_SAMPLE_LIMIT else max(1, SAMPLE_BUCKETS * DECISION_SAMPLE_LIMIT // total)
    picked = (sa.select(s.id, s.source, wk.label("wk")).where(live_win, s.bucket < keep)
              .cte("picked").prefix_with("MATERIALIZED"))
    dms = decision_ms_expr()
    decision = db.execute(
        sa.select(picked.c.wk, picked.c.source, _f.count(dms).label("n"),
                  _f.percentile_cont(0.5).within_group(dms).label("p50"),
                  _f.percentile_cont(0.95).within_group(dms).label("p95"))
        .select_from(picked.join(EV, EV.c.id == picked.c.id))
        .group_by(picked.c.wk, picked.c.source)).fetchall()
    sampled = keep < SAMPLE_BUCKETS
    merged: dict = {(r.wk, r.source): [r, None] for r in tool}
    for r in decision:
        merged.setdefault((r.wk, r.source), [None, None])[1] = r
    out = []
    for (week, source), (t, d) in sorted(merged.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        out.append({
            "week_start": week.date().isoformat(), "source": source,
            "decision_overhead_ms": {**(_percentiles(d.n, d.p50, d.p95) if d else _percentiles(0, 0, 0)),
                                     "sampled": sampled},
            "tool_or_model_duration_ms": _percentiles(t.n, t.p50, t.p95) if t else _percentiles(0, 0, 0)})
    return out


def _timed(section: str, ws, fn, *args):
    """Run one section and log its wall time (ms) and result size. Timings and counts only."""
    started = time.monotonic()
    result = fn(*args)
    size = len(result) if isinstance(result, (list, dict)) else None
    log.info(ADOPTION_SECTION_LOG_EVENT, section=section, workspace_id=str(ws),
             ms=int((time.monotonic() - started) * 1000), result_size=size)
    return result


def compute_adoption_metrics(db: Session, workspace_id, *, weeks: int = DEFAULT_WEEKS,
                             as_of: datetime | None = None, use_rollup: bool | None = None) -> dict:
    """All adoption measures for one workspace over the last ``weeks`` whole ISO weeks plus the current one.

    ``use_rollup`` None follows GUARD_ADOPTION_ROLLUP_ENABLED; the rollup is only used when every closed day
    has been finalised for the workspace, otherwise the raw path answers. ``data_source`` says which ran.
    """
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    ws = uuid.UUID(str(workspace_id))
    until = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    since = _week_start(until) - timedelta(weeks=weeks - 1)
    x = _Ctx(ws, since, until)
    started = time.monotonic()
    # Fixed statement, transaction-scoped: keeps the hash joins and percentile sorts in memory.
    db.execute(sa.text("SET LOCAL work_mem = '32MB'"))
    wanted = settings.guard_adoption_rollup_enabled if use_rollup is None else use_rollup
    rolled = bool(wanted and rollup_ready(db, ws, until))
    if wanted and not rolled:
        log.info(ADOPTION_SECTION_LOG_EVENT, section="rollup_fallback", workspace_id=str(ws), ms=0, result_size=None)
    weekly, funnel, retention = ((rollup.weekly_active, rollup.funnel, rollup.retention) if rolled
                                 else (_weekly_active, _funnel, _retention))
    totals = _timed("totals", ws, rollup.totals if rolled else _totals, db, x)
    out = {
        "metrics_version": METRICS_VERSION,
        "data_source": "rollup" if rolled else "raw",
        "window": {"since": since.isoformat(), "until": until.isoformat(), "weeks": weeks},
        "weekly_active_protected_agents": _timed("weekly_active", ws, weekly, db, x),
        "first_result": totals["first_result"],
        "conversion": _timed("conversion", ws, funnel, db, x),
        "retention": _timed("retention", ws, retention, db, x),
        "false_positives": _timed("false_positives", ws, _false_positives, db, x,
                                  totals["overrides"], totals["gated"]),
        "latency": _timed("latency", ws, _latency, db, x),
        "reliability": totals["reliability"],
    }
    log.info("guard.adoption_metrics.computed", workspace_id=str(ws), weeks=weeks, data_source=out["data_source"],
             total_ms=int((time.monotonic() - started) * 1000))
    return out


if __name__ == "__main__":  # owner-run baseline: python -m app.modules.guard.adoption_metrics <workspace_uuid> [weeks]
    import json
    import sys

    from app.core.database import SessionLocal
    import app.main  # noqa: F401 — register mappers

    session = SessionLocal()
    try:
        weeks_arg = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_WEEKS
        print(json.dumps(compute_adoption_metrics(session, sys.argv[1], weeks=weeks_arg), indent=2))
    finally:
        session.close()
