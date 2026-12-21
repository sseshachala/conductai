"""Error and fuzzing rules over the per-minute HTTP counters (ctx.http_counts).

Counter fields (see gatekeeper/constants.py): ``s:<status>`` per status for
status >= 400 and ``p:<METHOD> <template>:<status>`` per route template.
"""
from __future__ import annotations

from datetime import datetime

from app.modules.gatekeeper import constants as K
from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.signup_counters import cfg
from app.modules.gatekeeper.types import Finding, RuleContext


def _bucket(now: datetime) -> str:
    """15-minute bucket so an ongoing error storm keeps one fingerprint per window."""
    return f"{now:%Y%m%d%H}{now.minute // C.ERRORS_WINDOW_MINUTES}"


def _status_sum(counts: dict[str, int], lo: int, hi: int) -> int:
    total = 0
    for k, v in counts.items():
        if k.startswith(K.HTTP_FIELD_STATUS):
            code = k[len(K.HTTP_FIELD_STATUS):]
            if code.isdigit() and lo <= int(code) < hi:
                total += v
    return total


def _routes(counts: dict[str, int], lo: int, hi: int) -> dict[str, int]:
    """Per ``METHOD template`` totals for statuses in [lo, hi)."""
    out: dict[str, int] = {}
    for k, v in counts.items():
        if not k.startswith(K.HTTP_FIELD_PATH):
            continue
        route, _, code = k[len(K.HTTP_FIELD_PATH):].rpartition(":")
        if code.isdigit() and lo <= int(code) < hi:
            out[route] = out.get(route, 0) + v
    return out


@rule("errors.server_errors", "5xx responses in the last 5/15 minutes above threshold")
def errors_server_errors(ctx: RuleContext) -> list[Finding]:
    n15 = _status_sum(ctx.http_counts(C.ERRORS_WINDOW_MINUTES), 500, 600)
    n5 = _status_sum(ctx.http_counts(C.ERRORS_SHORT_WINDOW_MINUTES), 500, 600)
    warn = int(cfg("gatekeeper_errors_5xx_warn", C.ERRORS_5XX_WARN))
    crit = int(cfg("gatekeeper_errors_5xx_critical", C.ERRORS_5XX_CRITICAL))
    if n15 >= crit or n5 >= C.ERRORS_5XX_CRITICAL_5MIN:
        sev = "critical"
    elif n15 >= warn:
        sev = "warning"
    else:
        return []
    return [Finding(
        "errors.server_errors", sev, "5xx error rate",
        f"{n15} 5xx responses in {C.ERRORS_WINDOW_MINUTES} min, {n5} in {C.ERRORS_SHORT_WINDOW_MINUTES} min "
        f"(warn {warn}, critical {crit} per {C.ERRORS_WINDOW_MINUTES} min).",
        f"errors.server_errors:{_bucket(ctx.now)}",
        {"5xx_15m": n15, "5xx_5m": n5, "warn": warn, "critical": crit},
    )]


@rule("errors.route_5xx", "One route template producing repeated 5xx in 15 minutes")
def errors_route_5xx(ctx: RuleContext) -> list[Finding]:
    routes = _routes(ctx.http_counts(C.ERRORS_WINDOW_MINUTES), 500, 600)
    out = []
    for route, n in sorted(routes.items(), key=lambda kv: -kv[1])[: C.ERRORS_MAX_ROUTES]:
        if n < C.ERRORS_ROUTE_5XX_MIN:
            continue
        out.append(Finding(
            "errors.route_5xx", "critical" if n >= C.ERRORS_ROUTE_5XX_CRITICAL else "warning",
            f"5xx on {route}",
            f"{route} returned {n} 5xx responses in {C.ERRORS_WINDOW_MINUTES} min (threshold {C.ERRORS_ROUTE_5XX_MIN}).",
            f"errors.route_5xx:{route}:{_bucket(ctx.now)}",
            {"route": route, "count": n},
        ))
    return out


@rule("errors.validation_surge", "422 surge: input-validation fuzzing")
def errors_validation_surge(ctx: RuleContext) -> list[Finding]:
    counts = ctx.http_counts(C.ERRORS_WINDOW_MINUTES)
    n = int(counts.get(f"{K.HTTP_FIELD_STATUS}422", 0))
    t = int(cfg("gatekeeper_errors_422_surge", C.ERRORS_422_SURGE))
    if n < t:
        return []
    top = dict(sorted(_routes(counts, 422, 423).items(), key=lambda kv: -kv[1])[:5])
    return [Finding(
        "errors.validation_surge", "critical" if n >= t * C.ERRORS_422_CRITICAL_FACTOR else "warning",
        "422 surge (possible fuzzing)",
        f"{n} 422 responses in {C.ERRORS_WINDOW_MINUTES} min (threshold {t}); top routes: "
        f"{', '.join(f'{r}={c}' for r, c in top.items()) or 'n/a'}.",
        f"errors.validation_surge:{_bucket(ctx.now)}",
        {"422_15m": n, "threshold": t, "top_routes": top},
    )]


@rule("errors.not_found_scan", "404 surge across many distinct route templates (scanning)")
def errors_not_found_scan(ctx: RuleContext) -> list[Finding]:
    counts = ctx.http_counts(C.ERRORS_WINDOW_MINUTES)
    n = int(counts.get(f"{K.HTTP_FIELD_STATUS}404", 0))
    templates = _routes(counts, 404, 405)
    if n < C.ERRORS_404_SURGE or len(templates) < C.ERRORS_404_DISTINCT_TEMPLATES:
        return []
    top = dict(sorted(templates.items(), key=lambda kv: -kv[1])[:5])
    return [Finding(
        "errors.not_found_scan", "warning", "404 scanning",
        f"{n} 404 responses across {len(templates)} distinct route templates in {C.ERRORS_WINDOW_MINUTES} min "
        f"(threshold {C.ERRORS_404_SURGE} over {C.ERRORS_404_DISTINCT_TEMPLATES} templates).",
        f"errors.not_found_scan:{_bucket(ctx.now)}",
        {"404_15m": n, "distinct_templates": len(templates), "top_routes": top},
    )]
