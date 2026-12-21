"""Read helpers for the per-minute HTTP counters written by request_metrics."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.modules.gatekeeper import constants as C


def _decode(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def http_counts(redis: Any, now: datetime, minutes: int) -> dict[str, int]:
    """Sum counter fields over the last ``minutes`` whole minutes (inclusive of now)."""
    if redis is None or minutes <= 0:
        return {}
    end = int(now.timestamp() // 60)
    totals: dict[str, int] = {}
    pipe = redis.pipeline(transaction=False)
    for m in range(end - minutes + 1, end + 1):
        pipe.hgetall(f"{C.REDIS_HTTP_PREFIX}:{m}")
    for h in pipe.execute():
        for k, v in (h or {}).items():
            key = _decode(k)
            totals[key] = totals.get(key, 0) + int(v)
    return totals
