"""Adoption metrics read from the daily rollup (#2682), same output shapes as the raw path.

Closed days come from guard_adoption_daily / guard_adoption_user_daily; today's partial day is aggregated
from raw events with the same ``daily_select`` and unioned in. Latency stays raw (percentiles do not merge).
"""
from __future__ import annotations

from datetime import date, timedelta

import sqlalchemy as sa

from app.modules.guard.adoption_metrics_constants import RETENTION_DAYS, UNATTRIBUTED_ACTOR
from app.modules.guard.adoption_metrics_rollup_write import (
    DAILY, DAILY_NAMES, USER_DAILY, USER_DAILY_NAMES, daily_select, day_bounds, user_daily_select,
)
from app.modules.guard.adoption_metrics_scan import CONFIG, INBOX, MEMBERS, WORKSPACES, scan_cte
from app.modules.guard.adoption_metrics_util import iso, rate, week_of
from app.modules.guard.models import GuardAdoptionRollupState

STATE = GuardAdoptionRollupState.__table__
_f = sa.func


def rollup_ready(db, workspace_id, until) -> bool:
    """True when every closed day before ``until``'s UTC day has been finalised for this workspace."""
    through = db.execute(sa.select(STATE.c.backfilled_through).where(STATE.c.workspace_id == workspace_id)).scalar()
    return through is not None and through >= until.date() - timedelta(days=1)


class RollupCtx:
    """Unions closed rollup days with today's raw aggregate."""

    def __init__(self, x):
        self.x = x
        today = x.until.date()
        start, _ = day_bounds(today)
        scan = scan_cte(x.ws, start, x.until, from_ts=start)
        closed = sa.select(*[DAILY.c[n] for n in DAILY_NAMES]).where(DAILY.c.workspace_id == x.ws, DAILY.c.day < today)
        self.daily = sa.union_all(closed, daily_select(scan)).cte("daily")
        closed_users = sa.select(*[USER_DAILY.c[n] for n in USER_DAILY_NAMES]).where(
            USER_DAILY.c.workspace_id == x.ws, USER_DAILY.c.day < today)
        self.users = sa.union_all(closed_users, user_daily_select(scan)).cte("user_daily")
        self.since_day: date = x.since.date()


def weekly_active(db, x) -> list[dict]:
    d = RollupCtx(x)
    c = d.daily.c
    agent = sa.distinct(sa.tuple_(c.actor, c.ai_tool))
    wk = week_of(c.day)
    stmt = (sa.select(
        wk.label("wk"),
        _f.count(agent).filter(sa.and_(c.live_events > 0, c.actor != UNATTRIBUTED_ACTOR)).label("protected_agents"),
        _f.count(agent).filter(sa.and_(c.synthetic_events > 0, c.actor != UNATTRIBUTED_ACTOR)).label("synthetic_agents"),
        _f.coalesce(_f.sum(c.live_events).filter(c.actor == UNATTRIBUTED_ACTOR), 0).label("unattributed_events"))
        .where(c.day >= d.since_day).group_by(wk).order_by(wk))
    return [{"week_start": r.wk.date().isoformat(), "protected_agents": r.protected_agents,
             "synthetic_agents": r.synthetic_agents, "unattributed_events": int(r.unattributed_events)}
            for r in db.execute(stmt)]


def totals(db, x) -> dict:
    d = RollupCtx(x)
    c = d.daily.c
    win = c.day >= d.since_day

    def total(column):
        return _f.coalesce(_f.sum(column).filter(win), 0)
    t = db.execute(sa.select(
        _f.min(c.first_verified_at).label("first_verified"), _f.min(c.first_enforced_at).label("first_enforced"),
        _f.min(c.first_block_at).label("first_block"),
        total(c.live_events).label("enforced"), total(c.error_events).label("errors"),
        total(c.lifecycle_rows).label("lifecycle_rows"), total(c.lifecycle_failed).label("lifecycle_failed"),
        total(c.unavailable_blocks).label("unavailable_blocks"), total(c.timeout_events).label("timeouts"),
        total(c.override_events).label("overrides"), total(c.gated_events).label("gated"))).one()
    created = db.execute(sa.select(WORKSPACES.c.created_at).where(WORKSPACES.c.id == x.ws)).scalar()
    mode = db.execute(sa.select(CONFIG.c.fail_mode).where(CONFIG.c.workspace_id == x.ws)).scalar()

    def delta(moment):
        return int((moment - created).total_seconds()) if created and moment else None
    enforced, errors = int(t.enforced), int(t.errors)
    first = {"workspace_created_at": iso(created), "first_verification_at": iso(t.first_verified),
             "first_enforced_at": iso(t.first_enforced), "first_block_at": iso(t.first_block),
             "seconds_to_first_verification": delta(t.first_verified),
             "seconds_to_first_enforced": delta(t.first_enforced), "seconds_to_first_block": delta(t.first_block)}
    reliability = {
        "enforced_decisions": enforced, "error_decisions": errors, "error_rate": rate(errors, enforced + errors),
        "durable_audit_rows": int(t.lifecycle_rows), "durable_audit_incomplete": int(t.lifecycle_failed),
        "durable_audit_incomplete_rate": rate(int(t.lifecycle_failed), int(t.lifecycle_rows)),
        "fail_closed_unavailable_blocks": int(t.unavailable_blocks), "tool_timeouts": int(t.timeouts),
        "tool_timeout_rate": rate(int(t.timeouts), enforced), "configured_fail_mode": mode}
    return {"first_result": first, "reliability": reliability, "overrides": int(t.overrides), "gated": int(t.gated)}


def funnel(db, x) -> dict:
    d = RollupCtx(x)
    u = d.users.c
    members = (sa.select(MEMBERS.c.clerk_user_id)
               .where(MEMBERS.c.workspace_id == x.ws, MEMBERS.c.active).subquery("members"))
    per = (sa.select(u.clerk_user_id, _f.bool_or(u.installed).label("installed"),
                     _f.bool_or(u.protected).label("protected")).group_by(u.clerk_user_id).subquery("per"))
    row = db.execute(sa.select(
        sa.select(_f.count()).select_from(members).scalar_subquery().label("signed_up"),
        _f.count().filter(per.c.installed).label("installed"),
        _f.count().filter(per.c.protected).label("protected"),
    ).select_from(members.outerjoin(per, per.c.clerk_user_id == members.c.clerk_user_id))).one()
    signed, installed, protected = row.signed_up, row.installed, row.protected
    return {"signed_up": signed, "installed": installed, "protected": protected,
            "signup_to_install": rate(installed, signed), "install_to_protected": rate(protected, installed),
            "signup_to_protected": rate(protected, signed)}


def retention(db, x) -> dict:
    """Cohort = agents by first live UTC day; retained = active on a UTC day 7 to 13 after it."""
    c = RollupCtx(x).daily.c
    first_day = _f.min(c.day).over(partition_by=[c.actor, c.ai_tool]).label("first_day")
    stamped = (sa.select(c.actor, c.ai_tool, c.day, first_day)
               .where(c.live_events > 0, c.actor != UNATTRIBUTED_ACTOR).subquery("stamped"))
    per_agent = (sa.select(stamped.c.first_day, _f.bool_or(sa.and_(
        stamped.c.day >= stamped.c.first_day + RETENTION_DAYS,
        stamped.c.day < stamped.c.first_day + RETENTION_DAYS * 2)).label("retained"))
        .group_by(stamped.c.actor, stamped.c.ai_tool, stamped.c.first_day).subquery("per_agent"))
    mature = per_agent.c.first_day + RETENTION_DAYS * 2 <= x.until.date()
    row = db.execute(sa.select(
        _f.count().filter(mature).label("cohort"),
        _f.count().filter(sa.and_(mature, per_agent.c.retained)).label("retained"),
        _f.count().filter(~mature).label("immature")).select_from(per_agent)).one()
    return {"window_days": RETENTION_DAYS, "mature_cohort_agents": row.cohort, "retained_agents": row.retained,
            "immature_agents_excluded": row.immature, "seven_day_retention": rate(row.retained, row.cohort)}
