"""Signup integrity rules: spikes, repeated domains/names, disposable inboxes.

Workspace counts and names come from ``workspaces`` (not RLS-forced). Email
domains come from the domain-only Redis counters in ``signup_counters``
because signup addresses are not stored queryably.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.signup_counters import cfg, domain_counts, hour_bucket
from app.modules.gatekeeper.types import Finding, RuleContext
from app.modules.guard import trial_abuse


def _count_since(ctx: RuleContext, minutes: int) -> int:
    since = ctx.now - timedelta(minutes=minutes)
    return int(ctx.db.execute(
        text("SELECT count(*) FROM workspaces WHERE created_at >= :since AND created_at <= :now"),
        {"since": since, "now": ctx.now},
    ).scalar() or 0)


def _is_disposable(domain: str) -> bool:
    return trial_abuse.domain_blocked(f"x@{domain}")


def _safe_name(name: str) -> str:
    """Workspace names are user input; never echo an email address."""
    name = (name or "").strip()
    if "@" in name:
        name = "*@" + name.rsplit("@", 1)[-1]
    return name[: C.NAME_MAX_CHARS]


@rule("signup.spike", "New workspaces in the last hour (and last 10 minutes) above threshold")
def signup_spike(ctx: RuleContext) -> list[Finding]:
    hour = _count_since(ctx, C.SIGNUP_WINDOW_MINUTES)
    burst = _count_since(ctx, C.SIGNUP_BURST_WINDOW_MINUTES)
    warn = int(cfg("gatekeeper_signup_spike_warn", C.SIGNUP_SPIKE_WARN))
    crit = int(cfg("gatekeeper_signup_spike_critical", C.SIGNUP_SPIKE_CRITICAL))
    burst_min = int(cfg("gatekeeper_signup_burst_min", C.SIGNUP_BURST_MIN))
    if hour >= crit:
        sev = "critical"
    elif hour >= warn or burst >= burst_min:
        sev = "warning"
    else:
        return []
    return [Finding(
        "signup.spike", sev, "Signup spike",
        f"{hour} new workspaces in the last {C.SIGNUP_WINDOW_MINUTES} min, {burst} in the last "
        f"{C.SIGNUP_BURST_WINDOW_MINUTES} min (warn {warn}/h, critical {crit}/h, burst {burst_min}).",
        f"signup.spike:{hour_bucket(ctx.now)}",
        {"last_hour": hour, "last_10_min": burst, "warn": warn, "critical": crit},
    )]


@rule("signup.domain_repeat", "Same email domain on several new signups in the last hour")
def signup_domain_repeat(ctx: RuleContext) -> list[Finding]:
    n = int(cfg("gatekeeper_signup_domain_repeat", C.SIGNUP_DOMAIN_REPEAT_MIN))
    counts = domain_counts(ctx.redis, ctx.now, C.SIGNUP_KIND_CREATED, C.SIGNUP_WINDOW_MINUTES)
    out = []
    for domain, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        if count < n or domain in C.DOMAIN_REPEAT_ALLOWLIST:
            continue
        sev = "critical" if count >= C.SIGNUP_DOMAIN_REPEAT_CRITICAL else "warning"
        out.append(Finding(
            "signup.domain_repeat", sev, f"Repeated signup domain {domain}",
            f"{count} new signups from {domain} in the last {C.SIGNUP_WINDOW_MINUTES} min (threshold {n}).",
            f"signup.domain_repeat:{domain}:{hour_bucket(ctx.now)}",
            {"domain": domain, "count": count, "threshold": n},
        ))
    return out


@rule("signup.disposable_domain", "Signups or blocked trial attempts from disposable inbox domains")
def signup_disposable_domain(ctx: RuleContext) -> list[Finding]:
    window = C.SIGNUP_WINDOW_MINUTES
    created = {d: c for d, c in domain_counts(ctx.redis, ctx.now, C.SIGNUP_KIND_CREATED, window).items()
               if _is_disposable(d)}
    blocked = domain_counts(ctx.redis, ctx.now, C.SIGNUP_KIND_BLOCKED, window)
    out = []
    for domain, count in sorted(created.items(), key=lambda kv: -kv[1]):
        sev = "critical" if count >= C.SIGNUP_DOMAIN_REPEAT_MIN else "warning"
        out.append(Finding(
            "signup.disposable_domain", sev, f"Signup from disposable domain {domain}",
            f"{count} workspace(s) created from disposable domain {domain} in the last {window} min. "
            "The trial blocklist does not cover browser sign-up.",
            f"signup.disposable_domain:created:{domain}:{hour_bucket(ctx.now)}",
            {"domain": domain, "count": count, "kind": "created"},
        ))
    total_blocked = sum(blocked.values())
    if total_blocked:
        crit = int(cfg("gatekeeper_signup_blocked_critical", C.SIGNUP_BLOCKED_ATTEMPTS_CRITICAL))
        top = dict(sorted(blocked.items(), key=lambda kv: -kv[1])[:5])
        out.append(Finding(
            "signup.disposable_domain", "critical" if total_blocked >= crit else "info",
            "Blocked trial attempts from disposable domains",
            f"{total_blocked} trial attempts refused for blocked domains in the last {window} min "
            f"(critical at {crit}); top: {', '.join(f'{d}={c}' for d, c in top.items())}.",
            f"signup.disposable_domain:blocked:{hour_bucket(ctx.now)}",
            {"blocked_attempts": total_blocked, "top_domains": top, "critical": crit},
        ))
    return out


@rule("signup.name_repeat", "Same workspace name on several new workspaces in the last hour")
def signup_name_repeat(ctx: RuleContext) -> list[Finding]:
    n = int(cfg("gatekeeper_signup_name_repeat", C.SIGNUP_NAME_REPEAT_MIN))
    rows = ctx.db.execute(text("""
        SELECT lower(trim(name)) AS n, count(*) AS c FROM workspaces
        WHERE created_at >= :since AND created_at <= :now
        GROUP BY 1 HAVING count(*) >= :n ORDER BY c DESC
    """), {"since": ctx.now - timedelta(minutes=C.SIGNUP_WINDOW_MINUTES), "now": ctx.now, "n": n}).fetchall()
    out = []
    for row in rows:
        if row.n in C.NAME_REPEAT_IGNORE:
            continue
        name, count = _safe_name(row.n), int(row.c)
        sev = "critical" if count >= C.SIGNUP_NAME_REPEAT_CRITICAL else "warning"
        out.append(Finding(
            "signup.name_repeat", sev, "Repeated workspace name",
            f"{count} new workspaces named '{name}' in the last {C.SIGNUP_WINDOW_MINUTES} min (threshold {n}).",
            f"signup.name_repeat:{name}:{hour_bucket(ctx.now)}",
            {"name": name, "count": count, "threshold": n},
        ))
    return out


@rule("signup.unused_new_workspaces", "Workspaces older than 24h (under 7 days) with no recorded activity")
def signup_unused_new_workspaces(ctx: RuleContext) -> list[Finding]:
    count = int(ctx.db.execute(text("""
        SELECT count(*) FROM workspaces w
        WHERE w.created_at < :young AND w.created_at >= :old
          AND NOT EXISTS (SELECT 1 FROM guard_audit_events e WHERE e.workspace_id = w.id)
    """), {"young": ctx.now - timedelta(hours=C.UNUSED_WORKSPACE_MIN_AGE_HOURS),
           "old": ctx.now - timedelta(days=C.UNUSED_WORKSPACE_MAX_AGE_DAYS)}).scalar() or 0)
    if not count:
        return []
    return [Finding(
        "signup.unused_new_workspaces", "info", "Unused new workspaces",
        f"{count} workspaces created 1-{C.UNUSED_WORKSPACE_MAX_AGE_DAYS} days ago have no recorded "
        "activity (cleanup candidates).",
        f"signup.unused_new_workspaces:{ctx.now:%Y%m%d}",
        {"count": count},
    )]
