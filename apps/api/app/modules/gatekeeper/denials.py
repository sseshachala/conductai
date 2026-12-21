"""Per-minute permission-denial counters for ``auth.permission_denials``.

``check_permission`` raised 403s without logging or counting them, so this adds
one Redis HINCRBY per denial into ``gatekeeper:denied:<epoch_minute>``. Fields
carry the permission name or a fixed reason only: no user, workspace, token,
IP or path. Fails open: after a Redis error writes are skipped for
DENIAL_REDIS_BACKOFF_SECONDS so an outage costs at most one short timeout per
minute on the denial path, never on allowed requests.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import structlog

from app.core.config import settings
from app.modules.gatekeeper import phase2_constants as C

log = structlog.get_logger(__name__)

_client: Any = None
_skip_until = 0.0


def _redis() -> Any:
    global _client
    if _client is None:
        import redis as _r
        _client = _r.Redis.from_url(settings.redis_url,
                                    socket_timeout=C.DENIAL_REDIS_TIMEOUT_SECONDS,
                                    socket_connect_timeout=C.DENIAL_REDIS_TIMEOUT_SECONDS)
    return _client


def record_denial(*, permission: str | None = None, reason: str | None = None,
                  redis: Any = None) -> None:
    """Count one denial. Never raises."""
    global _skip_until
    if not settings.gatekeeper_enabled or time.monotonic() < _skip_until:
        return
    field = (f"{C.DENIAL_FIELD_PERMISSION}{permission[:100]}" if permission
             else f"{C.DENIAL_FIELD_REASON}{reason or 'unknown'}")
    key = f"{C.REDIS_DENIAL_PREFIX}:{int(time.time() // 60)}"
    try:
        pipe = (redis or _redis()).pipeline(transaction=False)
        pipe.hincrby(key, C.DENIAL_FIELD_TOTAL, 1)
        pipe.hincrby(key, field, 1)
        pipe.expire(key, C.DENIAL_COUNTER_TTL_SECONDS)
        pipe.execute()
    except Exception as exc:  # noqa: BLE001 - counting must never change the 403
        _skip_until = time.monotonic() + C.DENIAL_REDIS_BACKOFF_SECONDS
        log.warning("gatekeeper.denial_counter_unavailable", error_type=type(exc).__name__)


def denial_counts(redis: Any, now: datetime, minutes: int) -> dict[str, int]:
    """Sum denial fields over the last ``minutes`` whole minutes (inclusive of now)."""
    if redis is None or minutes <= 0:
        return {}
    end = int(now.timestamp() // 60)
    pipe = redis.pipeline(transaction=False)
    for m in range(end - minutes + 1, end + 1):
        pipe.hgetall(f"{C.REDIS_DENIAL_PREFIX}:{m}")
    totals: dict[str, int] = {}
    for h in pipe.execute():
        for k, v in (h or {}).items():
            key = k.decode() if isinstance(k, bytes) else str(k)
            totals[key] = totals.get(key, 0) + int(v)
    return totals
