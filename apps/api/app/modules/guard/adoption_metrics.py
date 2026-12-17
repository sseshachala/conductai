"""Adoption, retention and protected-agent metrics (#2682).

Read-only, metadata-only: counts and percentiles over existing audit rows. No
identifiers, emails or content leave this module. Definitions live in
docs/reference/adoption-metrics.md; constants in adoption_metrics_constants.py.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.modules.guard.usage_fold import FOLDED_EVENTS_SQL

from app.modules.guard.adoption_metrics_constants import (
    ACTOR_SQL, DECISION_MS_SQL, DEFAULT_WEEKS, ENFORCED_DECISIONS, ERROR_DECISION, FAILED_LIFECYCLE_STATES,
    FALSE_POSITIVE_REASON, MAX_WEEKS, METRICS_VERSION, OVERRIDE_DECISION, RETENTION_DAYS,
    SYNTHETIC_PARAMS, SYNTHETIC_SQL, UNAVAILABLE_RULE_ID,
)

log = structlog.get_logger("app.modules.guard.adoption_metrics")


def _week_start(moment: datetime) -> datetime:
    day = moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=day.weekday())


def _iso(value):
    return value.isoformat() if value else None


def _rate(num: int, den: int):
    return round(num / den, 4) if den else None


def _params(ws, since, until, **extra) -> dict:
    return {"ws": str(ws), "since": since, "until": until,
            "enforced": list(ENFORCED_DECISIONS), **SYNTHETIC_PARAMS, **extra}


_BASE = "e.workspace_id = :ws AND e.ts >= :since AND e.ts < :until"


def _weekly_active(db: Session, p: dict) -> list[dict]:
    rows = db.execute(text(f"""
        SELECT date_trunc('week', e.ts AT TIME ZONE 'UTC') AS wk,
               COUNT(DISTINCT ({ACTOR_SQL}, e.ai_tool)) FILTER (
                   WHERE NOT {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)
                         AND {ACTOR_SQL} IS NOT NULL) AS protected_agents,
               COUNT(DISTINCT ({ACTOR_SQL}, e.ai_tool)) FILTER (
                   WHERE {SYNTHETIC_SQL} AND {ACTOR_SQL} IS NOT NULL) AS synthetic_only_agents,
               COUNT(*) FILTER (WHERE NOT {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)
                                AND {ACTOR_SQL} IS NULL) AS unattributed_events
        FROM guard_audit_events e WHERE {_BASE}
        GROUP BY wk ORDER BY wk"""), p).fetchall()
    return [{"week_start": r.wk.date().isoformat(), "protected_agents": r.protected_agents,
             "synthetic_agents": r.synthetic_only_agents, "unattributed_events": r.unattributed_events}
            for r in rows]


def _first_result(db: Session, ws, until) -> dict:
    created = db.execute(text("SELECT created_at FROM workspaces WHERE id = :ws"), {"ws": str(ws)}).scalar()
    row = db.execute(text(f"""
        SELECT MIN(e.ts) FILTER (WHERE {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)) AS first_verified,
               MIN(e.ts) FILTER (WHERE NOT {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)) AS first_enforced,
               MIN(e.ts) FILTER (WHERE NOT {SYNTHETIC_SQL} AND e.decision = 'blocked') AS first_block
        FROM guard_audit_events e WHERE e.workspace_id = :ws AND e.ts < :until"""),
        _params(ws, None, until)).one()

    def delta(moment):
        return int((moment - created).total_seconds()) if created and moment else None
    return {"workspace_created_at": _iso(created), "first_verification_at": _iso(row.first_verified),
            "first_enforced_at": _iso(row.first_enforced), "first_block_at": _iso(row.first_block),
            "seconds_to_first_verification": delta(row.first_verified),
            "seconds_to_first_enforced": delta(row.first_enforced),
            "seconds_to_first_block": delta(row.first_block)}


def _funnel(db: Session, p: dict) -> dict:
    """Member funnel: signed up -> installed (any hook event) -> protected (live enforcement)."""
    row = db.execute(text(f"""
        WITH members AS (
            SELECT clerk_user_id FROM guard_member_config WHERE workspace_id = :ws AND active),
        per AS (
            SELECT e.clerk_user_id,
                   bool_or(e.decision <> 'verify_run' AND e.source = 'hook') AS installed,
                   bool_or(NOT {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)) AS protected
            FROM guard_audit_events e
            WHERE e.workspace_id = :ws AND e.ts < :until AND e.clerk_user_id IS NOT NULL
            GROUP BY e.clerk_user_id)
        SELECT (SELECT COUNT(*) FROM members) AS signed_up,
               COUNT(*) FILTER (WHERE per.installed) AS installed,
               COUNT(*) FILTER (WHERE per.protected) AS protected
        FROM members LEFT JOIN per ON per.clerk_user_id = members.clerk_user_id"""), p).one()
    signed, installed, protected = row.signed_up, row.installed, row.protected
    return {"signed_up": signed, "installed": installed, "protected": protected,
            "signup_to_install": _rate(installed, signed), "install_to_protected": _rate(protected, installed),
            "signup_to_protected": _rate(protected, signed)}


def _retention(db: Session, ws, until) -> dict:
    """Cohort = agents by first live enforced event; retained = active in days 7-13 after the first.

    One pass: a window function stamps each event with its agent's first timestamp, then a
    single GROUP BY decides retention per agent. (A correlated EXISTS over the CTE was
    quadratic in agents and took ~11 s on a 300k-event fixture.)
    """
    row = db.execute(text(f"""
        WITH live AS (
            SELECT {ACTOR_SQL} AS actor, e.ai_tool, e.ts
            FROM guard_audit_events e
            WHERE e.workspace_id = :ws AND e.ts < :until AND NOT {SYNTHETIC_SQL}
              AND e.decision = ANY(:enforced) AND {ACTOR_SQL} IS NOT NULL),
        stamped AS (
            SELECT actor, ai_tool, ts, MIN(ts) OVER (PARTITION BY actor, ai_tool) AS first_ts FROM live),
        per_agent AS (
            SELECT actor, ai_tool, first_ts,
                   bool_or(ts >= first_ts + make_interval(days => :ret)
                           AND ts < first_ts + make_interval(days => :ret * 2)) AS retained
            FROM stamped GROUP BY actor, ai_tool, first_ts)
        SELECT COUNT(*) FILTER (WHERE first_ts + make_interval(days => :ret * 2) <= :until) AS cohort,
               COUNT(*) FILTER (WHERE retained
                                AND first_ts + make_interval(days => :ret * 2) <= :until) AS retained,
               COUNT(*) FILTER (WHERE first_ts + make_interval(days => :ret * 2) > :until) AS immature
        FROM per_agent"""), _params(ws, None, until, ret=RETENTION_DAYS)).one()
    return {"window_days": RETENTION_DAYS, "mature_cohort_agents": row.cohort,
            "retained_agents": row.retained, "immature_agents_excluded": row.immature,
            "seven_day_retention": _rate(row.retained, row.cohort)}


def _false_positives(db: Session, p: dict) -> dict:
    row = db.execute(text("""
        SELECT COUNT(*) AS findings,
               COUNT(*) FILTER (WHERE status = 'resolved') AS resolved,
               COUNT(*) FILTER (WHERE status = 'resolved' AND resolved_reason = :fp) AS false_positive
        FROM guard_inbox WHERE workspace_id = :ws AND first_seen_at >= :since AND first_seen_at < :until"""),
        {**p, "fp": FALSE_POSITIVE_REASON}).one()
    ov = db.execute(text(f"""
        SELECT COUNT(*) FILTER (WHERE e.decision = :ov) AS overrides,
               COUNT(*) FILTER (WHERE e.decision IN ('blocked', 'approved', 'rejected')) AS gated
        FROM guard_audit_events e WHERE {_BASE} AND NOT {SYNTHETIC_SQL}"""), {**p, "ov": OVERRIDE_DECISION}).one()
    return {"findings": row.findings, "resolved": row.resolved, "marked_false_positive": row.false_positive,
            "false_positive_rate_of_resolved": _rate(row.false_positive, row.resolved),
            "approved_overrides": ov.overrides, "override_rate_of_gated": _rate(ov.overrides, ov.gated)}


def _percentiles(samples: int, p50, p95) -> dict:
    return {"samples": samples, "p50_ms": round(float(p50), 1) if samples else None,
            "p95_ms": round(float(p95), 1) if samples else None}


def _latency(db: Session, p: dict) -> list[dict]:
    """Per week and source, two separate distributions (never blended):

    - decision_overhead_ms: Guard's own policy evaluation time (hook pre-tool decision,
      gateway pre-dispatch policy phase), from routing_meta.decision_ms.
    - tool_or_model_duration_ms: how long the tool or model call ran (duration_ms).
    """
    rows = db.execute(text(f"""
        SELECT date_trunc('week', e.ts AT TIME ZONE 'UTC') AS wk, e.source,
               COUNT({DECISION_MS_SQL}) AS d_n,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY {DECISION_MS_SQL}) AS d_p50,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY {DECISION_MS_SQL}) AS d_p95,
               COUNT(e.duration_ms) AS t_n,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY e.duration_ms) AS t_p50,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY e.duration_ms) AS t_p95
        FROM {FOLDED_EVENTS_SQL} e
        WHERE {_BASE} AND NOT {SYNTHETIC_SQL} AND e.decision = ANY(:enforced)
        GROUP BY wk, e.source ORDER BY wk, e.source"""), p).fetchall()
    return [{"week_start": r.wk.date().isoformat(), "source": r.source,
             "decision_overhead_ms": _percentiles(r.d_n, r.d_p50, r.d_p95),
             "tool_or_model_duration_ms": _percentiles(r.t_n, r.t_p50, r.t_p95)} for r in rows]


def _reliability(db: Session, p: dict) -> dict:
    row = db.execute(text(f"""
        SELECT COUNT(*) FILTER (WHERE e.decision = ANY(:enforced)) AS enforced,
               COUNT(*) FILTER (WHERE e.decision = :err) AS errors,
               COUNT(*) FILTER (WHERE e.lifecycle_state IS NOT NULL) AS lifecycle_rows,
               COUNT(*) FILTER (WHERE e.lifecycle_state = ANY(:failed)) AS lifecycle_failed,
               COUNT(*) FILTER (WHERE e.rule_id = :unavailable) AS unavailable_blocks,
               COUNT(*) FILTER (WHERE e.execution_status = 'timeout') AS timeouts
        FROM {FOLDED_EVENTS_SQL} e WHERE {_BASE} AND NOT {SYNTHETIC_SQL}"""),
        {**p, "err": ERROR_DECISION, "failed": list(FAILED_LIFECYCLE_STATES),
         "unavailable": UNAVAILABLE_RULE_ID}).one()
    mode = db.execute(text("SELECT fail_mode FROM guard_config WHERE workspace_id = :ws"), p).scalar()
    return {"enforced_decisions": row.enforced, "error_decisions": row.errors,
            "error_rate": _rate(row.errors, row.enforced + row.errors),
            "durable_audit_rows": row.lifecycle_rows, "durable_audit_incomplete": row.lifecycle_failed,
            "durable_audit_incomplete_rate": _rate(row.lifecycle_failed, row.lifecycle_rows),
            "fail_closed_unavailable_blocks": row.unavailable_blocks,
            "tool_timeouts": row.timeouts,
            "tool_timeout_rate": _rate(row.timeouts, row.enforced),
            "configured_fail_mode": mode}


def compute_adoption_metrics(db: Session, workspace_id, *, weeks: int = DEFAULT_WEEKS,
                             as_of: datetime | None = None) -> dict:
    """All adoption measures for one workspace over the last ``weeks`` whole ISO weeks plus the current one."""
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    ws = uuid.UUID(str(workspace_id))
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    until = now
    since = _week_start(now) - timedelta(weeks=weeks - 1)
    p = _params(ws, since, until)
    out = {
        "metrics_version": METRICS_VERSION,
        "window": {"since": since.isoformat(), "until": until.isoformat(), "weeks": weeks},
        "weekly_active_protected_agents": _weekly_active(db, p),
        "first_result": _first_result(db, ws, until),
        "conversion": _funnel(db, p),
        "retention": _retention(db, ws, until),
        "false_positives": _false_positives(db, p),
        "latency": _latency(db, p),
        "reliability": _reliability(db, p),
    }
    log.info("guard.adoption_metrics.computed", workspace_id=str(ws), weeks=weeks)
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
