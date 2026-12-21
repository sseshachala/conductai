"""signup.no_mx: new signups from email domains that cannot receive mail.

A domain with no MX record and no A/AAAA record cannot receive the
verification email, so a signup from it means something bypassed or
automated the flow. Lookups are time-boxed, capped per run and cached in
Redis for a day. A DNS timeout or resolver error is "unknown", never a
finding. Evidence carries domains and counts only.
"""
from __future__ import annotations

from typing import Any

import dns.exception
import dns.resolver
import structlog

from app.modules.gatekeeper import mx_constants as M
from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.signup_counters import domain_counts, hour_bucket
from app.modules.gatekeeper.types import Finding, RuleContext

log = structlog.get_logger(__name__)


def _resolve(domain: str, rtype: str) -> bool | None:
    """True if records exist, False if definitively none, None if unknown."""
    try:
        dns.resolver.resolve(domain, rtype, lifetime=M.MX_TIMEOUT_SECONDS)
        return True
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return False
    except (dns.exception.Timeout, dns.resolver.NoNameservers, dns.exception.DNSException):
        return None


def mail_verdict(domain: str) -> str | None:
    """HAS_MAIL, NO_MAIL, or None when DNS could not answer."""
    mx = _resolve(domain, "MX")
    if mx:
        return M.HAS_MAIL
    if mx is None:
        return None
    for rtype in ("A", "AAAA"):
        found = _resolve(domain, rtype)
        if found:
            return M.HAS_MAIL
        if found is None:
            return None
    return M.NO_MAIL


def _cached_verdict(redis: Any, domain: str) -> str | None:
    key = f"{M.MX_CACHE_PREFIX}:{domain}"
    if redis is not None:
        try:
            hit = redis.get(key)
            if hit:
                return hit.decode() if isinstance(hit, bytes) else str(hit)
        except Exception as exc:  # noqa: BLE001 - cache is best effort
            log.debug("gatekeeper.mx_cache_read_failed", error_type=type(exc).__name__)
    verdict = mail_verdict(domain)
    if verdict and redis is not None:
        try:
            redis.set(key, verdict, ex=M.MX_CACHE_SECONDS)
        except Exception as exc:  # noqa: BLE001
            log.debug("gatekeeper.mx_cache_write_failed", error_type=type(exc).__name__)
    return verdict


@rule("signup.no_mx", "New signups from email domains with no mail server (no MX and no A/AAAA)")
def signup_no_mx(ctx: RuleContext) -> list[Finding]:
    counts = domain_counts(ctx.redis, ctx.now, C.SIGNUP_KIND_CREATED, C.SIGNUP_WINDOW_MINUTES)
    domains = [d for d, _ in sorted(counts.items(), key=lambda kv: -kv[1])
               if d and d not in C.DOMAIN_REPEAT_ALLOWLIST][: M.MX_MAX_LOOKUPS_PER_RUN]
    bad = {d: counts[d] for d in domains if _cached_verdict(ctx.redis, d) == M.NO_MAIL}
    if not bad:
        return []
    total = sum(bad.values())
    sev = "critical" if total >= M.NO_MAIL_CRITICAL else "warning"
    listed = ", ".join(f"{d} ({n})" for d, n in sorted(bad.items(), key=lambda kv: -kv[1]))
    return [Finding(
        "signup.no_mx", sev, "Signups from domains that cannot receive email",
        f"{total} new signup(s) in the last {C.SIGNUP_WINDOW_MINUTES} min from domains with no "
        f"mail server: {listed}.",
        f"signup.no_mx:{hour_bucket(ctx.now)}",
        {"domains": sorted(bad), "count": total},
    )]
