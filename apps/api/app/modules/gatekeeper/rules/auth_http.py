"""Phase 2 auth rules over Redis counters: failed auth, webhook forgery, trial
endpoint fuzzing, permission denials and probe-limiter blocks.

Inputs carry status codes, methods, coarse route templates, permission names
and already-hashed client keys only. See docs/reference/gatekeeper.md.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from app.core.config import settings
from app.modules.gatekeeper import constants as FC
from app.modules.gatekeeper import phase2_constants as C
from app.modules.gatekeeper.denials import denial_counts
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.types import Finding, RuleContext


def _hour(now: datetime) -> str:
    return now.strftime("%Y%m%d%H")


def _subject(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:12]


def _route_counts(counts: dict[str, int]) -> dict[tuple[str, str, int], int]:
    """Parse ``p:<METHOD> <template>:<status>`` fields into (method, template, status) -> n."""
    out: dict[tuple[str, str, int], int] = {}
    for key, n in counts.items():
        if not key.startswith(FC.HTTP_FIELD_PATH):
            continue
        body, _, status = key[len(FC.HTTP_FIELD_PATH):].rpartition(":")
        method, _, template = body.partition(" ")
        if not status.isdigit() or not template:
            continue
        k = (method, template, int(status))
        out[k] = out.get(k, 0) + n
    return out


def _under(template: str, prefix: str) -> bool:
    return template == prefix or template.startswith(prefix + "/")


def _severity(count: int, threshold: int, critical_at: int | None = None) -> str:
    critical_at = critical_at if critical_at is not None else threshold * C.CRITICAL_MULTIPLIER
    return "critical" if count >= critical_at else "warning"


def _status_total(counts: dict[str, int], statuses: tuple[int, ...]) -> int:
    return sum(counts.get(f"{FC.HTTP_FIELD_STATUS}{s}", 0) for s in statuses)


@rule("auth.failed_auth_burst", "401/403 surge across the API or on one route (credential stuffing, token guessing)")
def failed_auth_burst(ctx: RuleContext) -> list[Finding]:
    findings: list[Finding] = []
    short = ctx.http_counts(C.FAILED_AUTH_SHORT_MINUTES)
    long_ = ctx.http_counts(C.FAILED_AUTH_LONG_MINUTES)
    n5, n15 = _status_total(short, C.FAILED_AUTH_STATUSES), _status_total(long_, C.FAILED_AUTH_STATUSES)
    t5, t15 = settings.gatekeeper_auth_failed_5m, settings.gatekeeper_auth_failed_15m
    if n5 >= t5 or n15 >= t15:
        sev = "critical" if n5 >= t5 * C.CRITICAL_MULTIPLIER or n15 >= t15 * C.CRITICAL_MULTIPLIER else "warning"
        findings.append(Finding(
            "auth.failed_auth_burst", sev, "Failed-auth surge across the API",
            f"{n5} 401/403 responses in {C.FAILED_AUTH_SHORT_MINUTES} min (threshold {t5}), "
            f"{n15} in {C.FAILED_AUTH_LONG_MINUTES} min (threshold {t15}).",
            f"global:{_hour(ctx.now)}",
            {"count_5m": n5, "count_15m": n15, "threshold_5m": t5, "threshold_15m": t15},
        ))
    per_route: dict[tuple[str, str], dict[int, int]] = {}
    for (method, template, status), n in _route_counts(long_).items():
        if status in C.FAILED_AUTH_STATUSES:
            per_route.setdefault((method, template), {})[status] = n
    tr = settings.gatekeeper_auth_failed_route_15m
    for (method, template), mix in sorted(per_route.items()):
        total = sum(mix.values())
        if total < tr:
            continue
        route = f"{method} {template}"
        findings.append(Finding(
            "auth.failed_auth_burst", _severity(total, tr), f"Failed-auth surge on {route}",
            f"{total} 401/403 on {route} in {C.FAILED_AUTH_LONG_MINUTES} min (threshold {tr}); "
            "many failures on one endpoint suggests credential stuffing or token guessing.",
            f"route:{_subject(route)}:{_hour(ctx.now)}",
            {"route": route, "count_15m": total, "status_mix": {str(k): v for k, v in mix.items()},
             "threshold": tr},
        ))
    return findings


@rule("auth.webhook_signature_failures", "Rejected POSTs to /webhooks/* (forged or unsigned webhook probing)")
def webhook_signature_failures(ctx: RuleContext) -> list[Finding]:
    per_route: dict[str, dict[int, int]] = {}
    for (method, template, status), n in _route_counts(ctx.http_counts(C.WEBHOOK_WINDOW_MINUTES)).items():
        if method == C.WEBHOOK_METHOD and _under(template, C.WEBHOOK_PREFIX) and status in C.WEBHOOK_FAILURE_STATUSES:
            per_route.setdefault(template, {})[status] = n
    threshold = settings.gatekeeper_auth_webhook_failures_15m
    findings: list[Finding] = []
    for template, mix in sorted(per_route.items()):
        total = sum(mix.values())
        if total < threshold:
            continue
        findings.append(Finding(
            "auth.webhook_signature_failures", _severity(total, threshold, C.WEBHOOK_CRITICAL_15M),
            f"Rejected webhook deliveries on POST {template}",
            f"{total} POST {template} answered 400/401/403 in {C.WEBHOOK_WINDOW_MINUTES} min "
            f"(threshold {threshold}). Real providers sign correctly; this is usually forged or "
            "unsigned delivery probing. Check the provider dashboard for real delivery failures.",
            f"{_subject(template)}:{_hour(ctx.now)}",
            {"route": f"POST {template}", "count_15m": total,
             "status_mix": {str(k): v for k, v in mix.items()}, "threshold": threshold},
        ))
    return findings


@rule("auth.trial_probe", "4xx surge on anonymous /guard/trial/* and /guard/join (fuzzing)")
def trial_probe(ctx: RuleContext) -> list[Finding]:
    routes: dict[str, int] = {}
    statuses: dict[str, int] = {}
    for (method, template, status), n in _route_counts(ctx.http_counts(C.TRIAL_PROBE_WINDOW_MINUTES)).items():
        if not 400 <= status < 500 or status in C.TRIAL_PROBE_EXCLUDED_STATUSES:
            continue
        if not (template == C.TRIAL_PROBE_UNSAFE_TEMPLATE
                or any(_under(template, p) for p in C.TRIAL_PROBE_PREFIXES)):
            continue
        route = f"{method} {template}"
        routes[route] = routes.get(route, 0) + n
        statuses[str(status)] = statuses.get(str(status), 0) + n
    total = sum(routes.values())
    threshold = settings.gatekeeper_auth_trial_probe_15m
    if total < threshold:
        return []
    top = sorted(routes.items(), key=lambda kv: -kv[1])[: C.ROUTE_SAMPLE_MAX]
    return [Finding(
        "auth.trial_probe", _severity(total, threshold), "Fuzzing of anonymous trial/join endpoints",
        f"{total} 4xx on /guard/trial/* and /guard/join in {C.TRIAL_PROBE_WINDOW_MINUTES} min "
        f"(threshold {threshold}). Statuses {statuses}. Top routes: "
        + ", ".join(f"{r} x{n}" for r, n in top),
        f"anon:{_hour(ctx.now)}",
        {"count_15m": total, "status_mix": statuses, "routes": dict(top), "threshold": threshold},
    )]


@rule("auth.permission_denials", "Surge of require_permission 403 decisions")
def permission_denials(ctx: RuleContext) -> list[Finding]:
    counts = denial_counts(ctx.redis, ctx.now, C.DENIAL_WINDOW_MINUTES)
    total = counts.get(C.DENIAL_FIELD_TOTAL, 0)
    per = {k: v for k, v in counts.items() if k != C.DENIAL_FIELD_TOTAL}
    hot = {k: v for k, v in per.items() if v >= C.DENIALS_PER_PERMISSION_15M_THRESHOLD}
    threshold = settings.gatekeeper_auth_denials_15m
    if total < threshold and not hot:
        return []
    top = dict(sorted(per.items(), key=lambda kv: -kv[1])[: C.ROUTE_SAMPLE_MAX])
    sev = "critical" if total >= threshold * C.CRITICAL_MULTIPLIER else "warning"
    return [Finding(
        "auth.permission_denials", sev, "Permission-denied surge",
        f"{total} permission denials in {C.DENIAL_WINDOW_MINUTES} min (threshold {threshold}; "
        f"per permission {C.DENIALS_PER_PERMISSION_15M_THRESHOLD}). Top: {top}. "
        "A role probing actions it lacks, or a stolen low-privilege token.",
        f"denials:{_hour(ctx.now)}",
        {"count_15m": total, "top": top, "threshold": threshold},
    )]


@rule("auth.probe_limiter_trips", "Clients currently blocked by the probe-burst limiter (summary)")
def probe_limiter_trips(ctx: RuleContext) -> list[Finding]:
    if ctx.redis is None:
        return []
    blocked: list[str] = []
    for k in ctx.redis.scan_iter(match=C.PROBE_BLOCKED_PATTERN, count=200):
        blocked.append(k.decode() if isinstance(k, bytes) else str(k))
        if len(blocked) >= C.PROBE_SCAN_MAX_KEYS:
            break
    if not blocked:
        return []
    client_keys = sorted(k.rsplit(":", 1)[-1] for k in blocked)
    pipe = ctx.redis.pipeline(transaction=False)
    for ck in client_keys:
        pipe.exists(f"{C.PROBE_ALERTED_PREFIX}{ck}")
    unalerted = sum(1 for e in pipe.execute() if not e)
    sample = [ck[: C.PROBE_KEY_SAMPLE_HEX] for ck in client_keys[: C.PROBE_KEY_SAMPLE_MAX]]
    detail = (f"{len(client_keys)} client(s) blocked by the probe-burst limiter right now "
              f"(hashed keys {', '.join(sample)}).")
    if unalerted:
        detail += f" {unalerted} have no alert marker: the limiter's own Slack alert may not have run."
    return [Finding(
        "auth.probe_limiter_trips", "warning", "Probe-burst limiter blocks active", detail,
        f"blocked:{_hour(ctx.now)}",
        {"blocked": len(client_keys), "unalerted": unalerted, "sample_keys": sample},
    )]
