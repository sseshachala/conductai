"""Per-IP hourly caps for anonymous endpoints (OAuth registration, admin approve).

Keyed on a hash of the unforgeable client IP (app.core.client_ip). Fails open
when Redis or a client IP is unavailable: these endpoints have their own
checks, and an outage must not lock out legitimate clients.
"""
from __future__ import annotations

import hashlib
import time

import structlog
from fastapi import HTTPException
from starlette.requests import HTTPConnection

from app.core import anon_limit_constants as C
from app.core.client_ip import peer_ip

log = structlog.get_logger(__name__)


def _redis():
    import redis

    from app.core.config import settings
    return redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)


def enforce(bucket: str, request: HTTPConnection, cap: int, *, redis_client=None) -> None:
    """Raise 429 once this client IP exceeds ``cap`` calls to ``bucket`` this hour."""
    from app.core.config import settings
    if not settings.anon_limit_enabled:
        return
    ip = peer_ip(request)
    if not ip:
        return
    ip_hash = hashlib.sha256(ip.encode()).hexdigest()[: C.IP_HASH_HEX_LEN]
    key = f"{C.REDIS_PREFIX}:{bucket}:{ip_hash}:{int(time.time() // C.WINDOW_SECONDS)}"
    try:
        r = redis_client if redis_client is not None else _redis()
        pipe = r.pipeline()
        pipe.incr(key, 1)
        pipe.expire(key, C.WINDOW_SECONDS + 60)
        count = int(pipe.execute()[0] or 0)
    except Exception as exc:  # noqa: BLE001 - fail open, see module docstring
        log.warning("security.anon_limit_unavailable", bucket=bucket, error_type=type(exc).__name__)
        return
    if count > cap:
        log.warning(C.RATE_LIMITED_EVENT, bucket=bucket, client=ip_hash, count=count, cap=cap)
        raise HTTPException(status_code=429, detail="Too many requests; try again later.",
                            headers={"Retry-After": str(C.WINDOW_SECONDS)})
