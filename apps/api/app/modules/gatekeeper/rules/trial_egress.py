"""Trial egress rules: catch the 2026-12-24 key-exfiltration pattern early.

- trial.egress_config: a trial workspace holds a proxy_config (custom LLM
  upstream) or webhook integration. Trials have no reason to redirect egress.
- trial.custom_upstream_refused: the gateway refused to send the trial key to
  a custom upstream (rule_id ``trial-custom-upstream``): an active attempt.
- usage.many_ips: a young workspace called the gateway from many distinct
  client IPs in the last hour (rotating proxies).

Tables read (none RLS-forced): workspaces, integrations, guard_audit_events.
Findings carry workspace ids and counts only; never IPs or addresses.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from app.core.config import settings
from app.modules.gatekeeper import response_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.types import Finding, RuleContext

_EGRESS = text("""
    SELECT i.workspace_id, i.service, count(*) AS n, max(i.revision) AS max_rev
    FROM integrations i JOIN workspaces w ON w.id = i.workspace_id
    WHERE w.plan = :trial AND i.service = ANY(:services)
    GROUP BY i.workspace_id, i.service
    ORDER BY i.workspace_id
    LIMIT :lim
""")


@rule("trial.egress_config", "Trial workspace configured a custom LLM upstream or webhook")
def trial_egress_config(ctx: RuleContext) -> list[Finding]:
    services = sorted(C.EGRESS_SERVICES_CRITICAL | C.EGRESS_SERVICES_WARNING)
    rows = ctx.db.execute(_EGRESS, {"trial": C.TRIAL_PLAN, "services": services, "lim": C.ROW_LIMIT}).fetchall()
    day = ctx.now.strftime("%Y%m%d")
    out = []
    for r in rows:
        ws, svc = str(r.workspace_id), str(r.service)
        sev = "critical" if svc in C.EGRESS_SERVICES_CRITICAL else "warning"
        out.append(Finding(
            "trial.egress_config", sev, f"Trial workspace {ws} set {svc}",
            f"Trial workspace holds {int(r.n)} {svc} integration(s), highest revision {int(r.max_rev or 0)}. "
            "Trials should not redirect egress; check for key exfiltration.",
            f"{ws}:{svc}:{day}",
            {"workspace_id": ws, "service": svc, "integrations": int(r.n), "max_revision": int(r.max_rev or 0)},
        ))
    return out


_REFUSED = text("""
    SELECT workspace_id, count(*) AS n
    FROM guard_audit_events
    WHERE rule_id = :rid AND ts >= :since AND ts <= :now
    GROUP BY workspace_id
    ORDER BY n DESC
    LIMIT :lim
""")


@rule("trial.custom_upstream_refused", "Gateway refused to send the trial key to a custom upstream")
def trial_custom_upstream_refused(ctx: RuleContext) -> list[Finding]:
    since = ctx.now - timedelta(minutes=C.CUSTOM_UPSTREAM_WINDOW_MINUTES)
    rows = ctx.db.execute(_REFUSED, {"rid": C.CUSTOM_UPSTREAM_RULE_ID, "since": since,
                                     "now": ctx.now, "lim": C.ROW_LIMIT}).fetchall()
    hour = ctx.now.strftime("%Y%m%d%H")
    return [Finding(
        "trial.custom_upstream_refused", "critical", f"Trial key exfiltration attempt in workspace {r.workspace_id}",
        f"{int(r.n)} request(s) in the last {C.CUSTOM_UPSTREAM_WINDOW_MINUTES} min tried to send the trial key "
        "to a custom upstream and were refused.",
        f"{r.workspace_id}:{hour}",
        {"workspace_id": str(r.workspace_id), "refused": int(r.n)},
    ) for r in rows]


_MANY_IPS = text("""
    SELECT e.workspace_id, count(DISTINCT e.client_ip) AS ips, count(*) AS n, w.plan
    FROM guard_audit_events e JOIN workspaces w ON w.id = e.workspace_id
    WHERE e.ts >= :since AND e.ts <= :now AND e.client_ip IS NOT NULL AND w.created_at >= :young
    GROUP BY e.workspace_id, w.plan
    HAVING count(DISTINCT e.client_ip) >= :threshold
    ORDER BY ips DESC
    LIMIT :lim
""")


@rule("usage.many_ips", "Young workspace calling from many distinct client IPs in the last hour")
def usage_many_ips(ctx: RuleContext) -> list[Finding]:
    threshold = int(settings.gatekeeper_trial_many_ips or C.MANY_IPS_DEFAULT)
    rows = ctx.db.execute(_MANY_IPS, {
        "since": ctx.now - timedelta(minutes=C.MANY_IPS_WINDOW_MINUTES), "now": ctx.now,
        "young": ctx.now - timedelta(days=C.MANY_IPS_YOUNG_DAYS), "threshold": threshold, "lim": C.ROW_LIMIT,
    }).fetchall()
    hour = ctx.now.strftime("%Y%m%d%H")
    out = []
    for r in rows:
        ips = int(r.ips)
        sev = "critical" if ips >= threshold * 2 or r.plan == C.TRIAL_PLAN else "warning"
        out.append(Finding(
            "usage.many_ips", sev, f"Workspace {r.workspace_id} used {ips} client IPs",
            f"{ips} distinct client IPs across {int(r.n)} events in the last {C.MANY_IPS_WINDOW_MINUTES} min "
            f"(threshold {threshold}; plan {r.plan}). Rotating proxies suggest automation or abuse.",
            f"{r.workspace_id}:{hour}",
            {"workspace_id": str(r.workspace_id), "distinct_ips": ips, "events": int(r.n),
             "plan": str(r.plan), "threshold": threshold},
        ))
    return out
