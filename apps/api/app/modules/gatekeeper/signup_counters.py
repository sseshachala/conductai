"""Domain-only signup counters in Redis, plus small helpers for Phase 1 rules.

Signup emails are not stored queryably (``users`` is not populated by the
onboarding path; ``workspaces`` has no email), so the signup paths record the
email *domain* here: never the address, never an IP. Buckets are 10 minutes,
keys expire after 3 hours. Writes fail open: a Redis error never affects a
signup.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog

from app.core.config import settings
from app.modules.gatekeeper import phase1_constants as C

log = structlog.get_logger(__name__)
_client: Any = None


def cfg(name: str, default: Any) -> Any:
    """Operator override from settings, else the constant default."""
    value = getattr(settings, name, None)
    return default if value is None else value


def hour_bucket(now: datetime) -> str:
    return now.strftime("%Y%m%d%H")


def domain_of(email: str | None) -> str:
    if not email or "@" not in email:
        return ""
    return email.rsplit("@", 1)[-1].strip().lower().rstrip(".")[: C.DOMAIN_MAX_CHARS]


def _redis() -> Any:
    global _client
    if _client is None:
        from app.modules.gatekeeper.runner import _redis as _make
        _client = _make()
    return _client


def _key(kind: str, epoch_bucket: int) -> str:
    return f"{C.SIGNUP_COUNTER_PREFIX}:{kind}:{epoch_bucket}"


def record_domain(kind: str, domain: str, *, redis: Any = None, now: float | None = None) -> None:
    """Count one signup (or blocked attempt) for ``domain``. Never raises."""
    domain = (domain or "").strip().lower()[: C.DOMAIN_MAX_CHARS]
    if not domain or not settings.gatekeeper_enabled:
        return
    try:
        import time
        r = redis if redis is not None else _redis()
        if r is None:
            return
        key = _key(kind, int((now if now is not None else time.time()) // C.SIGNUP_BUCKET_SECONDS))
        pipe = r.pipeline(transaction=False)
        pipe.hincrby(key, domain, 1)
        pipe.expire(key, C.SIGNUP_COUNTER_TTL_SECONDS)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001 - counters must never break signup
        log.warning("gatekeeper.signup_counter_failed", kind=kind, error_type=type(exc).__name__)


def record_signup_email(email: str | None) -> None:
    record_domain(C.SIGNUP_KIND_CREATED, domain_of(email))


def domain_counts(redis: Any, now: datetime, kind: str, minutes: int) -> dict[str, int]:
    """Sum domain counters over the buckets covering the last ``minutes``."""
    if redis is None or minutes <= 0:
        return {}
    end = int(now.timestamp() // C.SIGNUP_BUCKET_SECONDS)
    n = max(1, -(-minutes * 60 // C.SIGNUP_BUCKET_SECONDS))
    pipe = redis.pipeline(transaction=False)
    for b in range(end - n + 1, end + 1):
        pipe.hgetall(_key(kind, b))
    totals: dict[str, int] = {}
    for h in pipe.execute():
        for k, v in (h or {}).items():
            d = k.decode() if isinstance(k, bytes) else str(k)
            totals[d] = totals.get(d, 0) + int(v)
    return totals
