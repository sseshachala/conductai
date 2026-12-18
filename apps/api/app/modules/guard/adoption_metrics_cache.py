"""Short-lived response cache for the adoption metrics (#2682).

Keyed per (workspace, weeks, metrics version): one tenant can never read another's entry. Redis when it is
reachable (same ``redis_url`` pattern as share.py), else a small in-process dict. Cache failures never fail
the request; they are logged and treated as a miss. Stored values are the aggregate result only.
"""
from __future__ import annotations

import json
import threading
import time

import structlog

from app.core.config import settings
from app.modules.guard.adoption_metrics_constants import (
    CACHE_KEY_PREFIX, CACHE_LOG_EVENT, CACHE_TTL_SECONDS, METRICS_VERSION,
)

log = structlog.get_logger("app.modules.guard.adoption_metrics")
_local: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()


def cache_key(workspace_id, weeks: int) -> str:
    return f"{CACHE_KEY_PREFIX}:v{METRICS_VERSION}:{workspace_id}:{int(weeks)}"


def redis_client():
    import redis as _redis_lib
    return _redis_lib.Redis.from_url(settings.redis_url, decode_responses=True,
                                     socket_connect_timeout=1, socket_timeout=1)


def get(workspace_id, weeks: int) -> dict | None:
    key = cache_key(workspace_id, weeks)
    try:
        raw = redis_client().get(key)
    except Exception as exc:  # noqa: BLE001 - cache must never fail the request
        log.warning(CACHE_LOG_EVENT, outcome="redis_unavailable", error=type(exc).__name__)
        raw = None
        with _lock:
            entry = _local.get(key)
            if entry and entry[0] > time.monotonic():
                raw = entry[1]
    return json.loads(raw) if raw else None


def put(workspace_id, weeks: int, value: dict) -> bool:
    """Store ``value``; True when it reached Redis, False when only the in-process fallback holds it."""
    key, raw = cache_key(workspace_id, weeks), json.dumps(value)
    try:
        redis_client().setex(key, CACHE_TTL_SECONDS, raw)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning(CACHE_LOG_EVENT, outcome="redis_unavailable", error=type(exc).__name__)
        with _lock:
            _local[key] = (time.monotonic() + CACHE_TTL_SECONDS, raw)
        return False


def clear_local_for_tests() -> None:
    with _lock:
        _local.clear()
