"""Usage abuse rules over gateway audit rows.

Source: ``guard_audit_events`` rows with ``source='gateway'`` (one row per
gateway request, ``cost_usd_after`` = settled spend, ``rule_id`` set on
refusals). The table has no FORCE ROW LEVEL SECURITY, so the worker reads it
directly. It has no ts-only index, so every query walks ``workspaces`` and
uses the per-workspace ``(workspace_id, source, ts)`` / ``(workspace_id,
rule_id, ts)`` indexes through LATERAL subqueries.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import bindparam, text

from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.signup_counters import cfg, hour_bucket
from app.modules.gatekeeper.types import Finding, RuleContext

_PER_SUBJECT_SQL = text("""
    SELECT w.id AS workspace_id, u.agent_identity_id, u.req_1h, u.cost_1h, u.req_prev, u.cost_prev
    FROM workspaces w
    CROSS JOIN LATERAL (
        SELECT e.agent_identity_id,
               count(*) FILTER (WHERE e.ts >= :h1) AS req_1h,
               coalesce(sum(e.cost_usd_after) FILTER (WHERE e.ts >= :h1), 0) AS cost_1h,
               count(*) FILTER (WHERE e.ts < :h1) AS req_prev,
               coalesce(sum(e.cost_usd_after) FILTER (WHERE e.ts < :h1), 0) AS cost_prev
        FROM guard_audit_events e
        WHERE e.workspace_id = w.id AND e.source = 'gateway' AND e.ts >= :base AND e.ts <= :now
        GROUP BY e.agent_identity_id
    ) u
    WHERE EXISTS (SELECT 1 FROM guard_audit_events a
                  WHERE a.workspace_id = w.id AND a.source = 'gateway' AND a.ts >= :h1 AND a.ts <= :now)
""")

_NEW_WS_SQL = text("""
    SELECT w.id AS workspace_id, w.plan, u.req, u.cost
    FROM workspaces w
    CROSS JOIN LATERAL (
        SELECT count(*) AS req, coalesce(sum(e.cost_usd_after), 0) AS cost
        FROM guard_audit_events e
        WHERE e.workspace_id = w.id AND e.source = 'gateway' AND e.ts >= w.created_at AND e.ts <= :now
    ) u
    WHERE w.created_at >= :young AND w.created_at <= :now
""")

_TRIAL_HITS_SQL = text("""
    SELECT w.id AS workspace_id, u.hits
    FROM workspaces w
    CROSS JOIN LATERAL (
        SELECT count(*) AS hits FROM guard_audit_events e
        WHERE e.workspace_id = w.id AND e.rule_id IN :rule_ids AND e.ts >= :h1 AND e.ts <= :now
    ) u
    WHERE w.plan = :plan AND u.hits > 0
""").bindparams(bindparam("rule_ids", expanding=True))


def _excess(req: int, cost: float, prev_req: int, prev_cost: float) -> tuple[str | None, str]:
    """Severity and reason when one subject's last hour is abusive."""
    req_t = int(cfg("gatekeeper_usage_requests_per_hour", C.USAGE_REQUESTS_PER_HOUR))
    spend_t = float(cfg("gatekeeper_usage_spend_per_hour_usd", C.USAGE_SPEND_PER_HOUR_USD))
    if req >= req_t * C.USAGE_REQUESTS_CRITICAL_FACTOR or cost >= spend_t * C.USAGE_REQUESTS_CRITICAL_FACTOR:
        return "critical", f"{req} requests / ${cost:.2f} in 1h (critical at {req_t * C.USAGE_REQUESTS_CRITICAL_FACTOR} or ${spend_t * C.USAGE_REQUESTS_CRITICAL_FACTOR:.0f})"
    if req >= req_t or cost >= spend_t:
        return "warning", f"{req} requests / ${cost:.2f} in 1h (threshold {req_t} or ${spend_t:.0f})"
    avg_req = prev_req / C.USAGE_BASELINE_HOURS
    avg_cost = prev_cost / C.USAGE_BASELINE_HOURS
    if req >= C.USAGE_BASELINE_MIN_REQUESTS and req >= C.USAGE_BASELINE_FACTOR * max(avg_req, 1.0):
        return "warning", (f"{req} requests in 1h vs {avg_req:.1f}/h previous-day average "
                           f"(>= {C.USAGE_BASELINE_FACTOR:g}x)")
    if cost >= spend_t / 4 and avg_cost > 0 and cost >= C.USAGE_BASELINE_FACTOR * avg_cost:
        return "warning", f"${cost:.2f} in 1h vs ${avg_cost:.2f}/h previous-day average"
    return None, ""


@rule("usage.hourly_spike", "Workspace or agent identity gateway requests/spend in the last hour far above normal")
def usage_hourly_spike(ctx: RuleContext) -> list[Finding]:
    h1 = ctx.now - timedelta(minutes=C.USAGE_WINDOW_MINUTES)
    base = h1 - timedelta(hours=C.USAGE_BASELINE_HOURS)
    rows = ctx.db.execute(_PER_SUBJECT_SQL, {"h1": h1, "base": base, "now": ctx.now}).fetchall()
    per_ws: dict[str, list[Any]] = defaultdict(lambda: [0, 0.0, 0, 0.0])
    subjects: list[tuple[str, str, str | None, int, float, int, float]] = []
    for r in rows:
        ws = str(r.workspace_id)
        vals = (int(r.req_1h), float(r.cost_1h or 0), int(r.req_prev), float(r.cost_prev or 0))
        for i, v in enumerate(vals):
            per_ws[ws][i] += v
        if r.agent_identity_id:
            subjects.append(("agent", ws, str(r.agent_identity_id), *vals))
    subjects = [("workspace", ws, None, *v) for ws, v in per_ws.items()] + subjects
    out = []
    for kind, ws, agent, req, cost, prev_req, prev_cost in subjects:
        sev, why = _excess(req, cost, prev_req, prev_cost)
        if not sev:
            continue
        subject = f"agent {agent}" if agent else f"workspace {ws}"
        out.append(Finding(
            "usage.hourly_spike", sev, f"Gateway usage spike ({kind})",
            f"{subject} (workspace {ws}): {why}.",
            f"usage.hourly_spike:{kind}:{agent or ws}:{hour_bucket(ctx.now)}",
            {"workspace_id": ws, "agent_identity_id": agent, "requests_1h": req,
             "spend_1h_usd": round(cost, 4), "prev_day_requests": prev_req},
        ))
    out.sort(key=lambda f: f.severity != "critical")
    return out[: C.USAGE_MAX_FINDINGS]


@rule("usage.new_workspace_heavy", "Workspaces younger than 24h with significant gateway usage")
def usage_new_workspace_heavy(ctx: RuleContext) -> list[Finding]:
    req_t = int(cfg("gatekeeper_usage_new_workspace_requests", C.NEW_WORKSPACE_REQUESTS))
    rows = ctx.db.execute(_NEW_WS_SQL, {
        "young": ctx.now - timedelta(hours=C.NEW_WORKSPACE_AGE_HOURS), "now": ctx.now}).fetchall()
    out = []
    for r in rows:
        req, cost = int(r.req), float(r.cost or 0)
        if req < req_t and cost < C.NEW_WORKSPACE_SPEND_USD:
            continue
        ws = str(r.workspace_id)
        out.append(Finding(
            "usage.new_workspace_heavy", "warning", "Heavy gateway use by a new workspace",
            f"workspace {ws} (plan {r.plan}, <{C.NEW_WORKSPACE_AGE_HOURS}h old): {req} gateway requests, "
            f"${cost:.2f} (threshold {req_t} or ${C.NEW_WORKSPACE_SPEND_USD:.0f}).",
            f"usage.new_workspace_heavy:{ws}:{ctx.now:%Y%m%d}",
            {"workspace_id": ws, "plan": r.plan, "requests": req, "spend_usd": round(cost, 4)},
        ))
    return out[: C.USAGE_MAX_FINDINGS]


@rule("usage.trial_limit_hits", "Trial workspaces repeatedly hitting rate, quota or budget limits")
def usage_trial_limit_hits(ctx: RuleContext) -> list[Finding]:
    warn = int(cfg("gatekeeper_usage_trial_limit_hits", C.TRIAL_LIMIT_HITS_WARN))
    rows = ctx.db.execute(_TRIAL_HITS_SQL, {
        "rule_ids": list(C.TRIAL_LIMIT_RULE_IDS), "plan": C.TRIAL_PLAN,
        "h1": ctx.now - timedelta(minutes=C.USAGE_WINDOW_MINUTES), "now": ctx.now}).fetchall()
    out = []
    for r in rows:
        hits = int(r.hits)
        if hits < warn:
            continue
        ws = str(r.workspace_id)
        out.append(Finding(
            "usage.trial_limit_hits", "critical" if hits >= C.TRIAL_LIMIT_HITS_CRITICAL else "warning",
            "Trial workspace hammering its limits",
            f"trial workspace {ws}: {hits} limit refusals (rate/quota/budget) in the last hour (threshold {warn}).",
            f"usage.trial_limit_hits:{ws}:{hour_bucket(ctx.now)}",
            {"workspace_id": ws, "limit_hits_1h": hits, "threshold": warn},
        ))
    return out[: C.USAGE_MAX_FINDINGS]
