"""Adaptive baselines for gatekeeper metrics, stored in Redis (Phase 3).

One sample per metric per hour bucket, written twice:

- ``gatekeeper:baseline:<metric>:how:<slot>`` hash, field = bucket epoch,
  value = sample, slot = hour-of-week (0..167, Monday 00:00 UTC = 0); kept
  ~5 weeks.
- ``gatekeeper:baseline:<metric>:recent`` hash, same fields; kept 8 days.

Writes are HSET on the bucket epoch, so re-recording a bucket overwrites
rather than double counts. ``assess`` compares a value with the median of
prior samples, picking the most specific method with enough history:

1. hour_of_week: same slot in prior weeks (>= MIN_WEEKLY_SAMPLES)
2. hour_of_day:  same UTC hour in the last 7 days (>= MIN_DAILY_SAMPLES)
3. recent_hours: any hour in the last RECENT_WINDOW_HOURS (>= MIN_RECENT_SAMPLES)
4. cold_start:   none of the above; ``score`` is 0 and no anomaly is claimed.

score = (value - median) / spread, spread = max(1.4826 * MAD,
sqrt(median), 0.25 * median, 1). Every Redis error degrades to ``None`` / ``False``.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog

from app.modules.gatekeeper import baseline_constants as B

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Assessment:
    expected: float
    spread: float
    score: float            # robust z: (value - expected) / spread; 0 on cold start
    cold_start: bool
    method: str
    samples: int


# --- pure math -------------------------------------------------------------

def median(xs: Sequence[float]) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    mid = len(s) // 2
    return float(s[mid]) if len(s) % 2 else (s[mid - 1] + s[mid]) / 2.0


def mad(xs: Sequence[float], center: float | None = None) -> float:
    """Median absolute deviation (unscaled)."""
    if not xs:
        return 0.0
    c = median(xs) if center is None else center
    return median([abs(x - c) for x in xs])


def spread_for(samples: Sequence[float], expected: float) -> float:
    return max(B.MAD_SCALE * mad(samples, expected),
               B.POISSON_FACTOR * math.sqrt(max(expected, 0.0)),
               B.MIN_RELATIVE_SPREAD * max(expected, 0.0),
               B.MIN_SPREAD)


def assess_samples(value: float, weekly: Sequence[float], daily: Sequence[float],
                   recent: Sequence[float]) -> Assessment:
    """Deterministic core of ``assess``; inputs are prior samples only."""
    for method, samples, need in ((B.METHOD_WEEKLY, weekly, B.MIN_WEEKLY_SAMPLES),
                                  (B.METHOD_DAILY, daily, B.MIN_DAILY_SAMPLES),
                                  (B.METHOD_RECENT, recent, B.MIN_RECENT_SAMPLES)):
        if len(samples) >= need:
            expected = median(samples)
            spread = spread_for(samples, expected)
            return Assessment(expected, spread, (value - expected) / spread, False, method, len(samples))
    pool = list(recent)
    expected = median(pool)
    return Assessment(expected, spread_for(pool, expected), 0.0, True, B.METHOD_COLD, len(pool))


# --- buckets ---------------------------------------------------------------

def bucket_start(ts: datetime | float) -> int:
    """Epoch seconds of the hour bucket containing ``ts``."""
    epoch = ts.timestamp() if isinstance(ts, datetime) else float(ts)
    return int(epoch // B.BUCKET_SECONDS) * B.BUCKET_SECONDS


def hour_of_week(bucket: int) -> int:
    dt = datetime.fromtimestamp(bucket, tz=timezone.utc)
    return dt.weekday() * 24 + dt.hour


def _slot_key(metric: str, slot: int) -> str:
    return f"{B.REDIS_BASELINE_PREFIX}:{metric}:how:{slot}"


def _recent_key(metric: str) -> str:
    return f"{B.REDIS_BASELINE_PREFIX}:{metric}:recent"


def _parse(h: dict[Any, Any] | None) -> dict[int, float]:
    out: dict[int, float] = {}
    for k, v in (h or {}).items():
        try:
            out[int(k.decode() if isinstance(k, bytes) else k)] = float(v.decode() if isinstance(v, bytes) else v)
        except (TypeError, ValueError):
            continue
    return out


def _epochs(keys: Iterable[Any]) -> list[int]:
    out = []
    for k in keys or ():
        try:
            out.append(int(k.decode() if isinstance(k, bytes) else k))
        except (TypeError, ValueError):
            continue
    return out


def _stale(fields: Iterable[int], cutoff: int) -> list[str]:
    return [str(f) for f in fields if f < cutoff]


# --- Redis store -----------------------------------------------------------

def recorded_value(redis: Any, metric: str, bucket: datetime | int) -> float | None:
    """Value already stored for this bucket, or None (also on Redis errors)."""
    if redis is None:
        return None
    b = bucket_start(bucket)
    try:
        v = redis.hget(_recent_key(metric), str(b))
        return None if v is None else float(v.decode() if isinstance(v, bytes) else v)
    except Exception as exc:  # noqa: BLE001
        log.warning("gatekeeper.baseline_redis_error", op="recorded_value", error_type=type(exc).__name__)
        return None


def record(redis: Any, metric: str, bucket: datetime | int, value: float) -> bool:
    """Store one sample for ``bucket`` (floored to the hour). Idempotent per bucket."""
    if redis is None:
        return False
    b = bucket_start(bucket)
    sk, rk = _slot_key(metric, hour_of_week(b)), _recent_key(metric)
    try:
        pipe = redis.pipeline(transaction=False)
        pipe.hset(sk, str(b), repr(float(value)))
        pipe.hset(rk, str(b), repr(float(value)))
        pipe.expire(sk, B.WEEKLY_RETENTION_SECONDS)
        pipe.expire(rk, B.RECENT_RETENTION_SECONDS)
        pipe.hkeys(sk)
        pipe.hkeys(rk)
        res = pipe.execute()
        prune = redis.pipeline(transaction=False)
        old_s = _stale(_epochs(res[4]), b - B.WEEKLY_RETENTION_SECONDS)
        old_r = _stale(_epochs(res[5]), b - B.RECENT_RETENTION_SECONDS)
        if old_s:
            prune.hdel(sk, *old_s)
        if old_r:
            prune.hdel(rk, *old_r)
        if old_s or old_r:
            prune.execute()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("gatekeeper.baseline_redis_error", op="record", error_type=type(exc).__name__)
        return False


def history(redis: Any, metric: str, bucket: datetime | int) -> tuple[list[float], list[float], list[float]]:
    """(weekly, daily, recent) prior samples for ``bucket``; excludes the bucket itself."""
    b = bucket_start(bucket)
    pipe = redis.pipeline(transaction=False)
    pipe.hgetall(_slot_key(metric, hour_of_week(b)))
    pipe.hgetall(_recent_key(metric))
    slot_h, recent_h = (_parse(h) for h in pipe.execute())
    weekly = [v for t, v in sorted(slot_h.items()) if b - B.WEEKLY_RETENTION_SECONDS <= t < b]
    hour = (b // B.BUCKET_SECONDS) % 24
    daily = [v for t, v in sorted(recent_h.items())
             if b - B.DAILY_LOOKBACK_HOURS * B.BUCKET_SECONDS <= t < b and (t // B.BUCKET_SECONDS) % 24 == hour]
    recent = [v for t, v in sorted(recent_h.items())
              if b - B.RECENT_WINDOW_HOURS * B.BUCKET_SECONDS <= t < b]
    return weekly, daily, recent


def assess(redis: Any, metric: str, value: float, now: datetime | int) -> Assessment | None:
    """Compare ``value`` (the sample for the hour bucket containing ``now``)
    with that metric's baseline. None when Redis is missing or failing."""
    if redis is None:
        return None
    try:
        weekly, daily, recent = history(redis, metric, now)
    except Exception as exc:  # noqa: BLE001
        log.warning("gatekeeper.baseline_redis_error", op="assess", error_type=type(exc).__name__)
        return None
    return assess_samples(float(value), weekly, daily, recent)


def observe(redis: Any, metric: str, bucket: datetime | int, value: float) -> Assessment | None:
    """Record then assess one bucket. Recording first keeps history growing even
    when nothing alerts; the bucket's own sample is excluded from its baseline."""
    if not record(redis, metric, bucket, value):
        return None
    return assess(redis, metric, value, bucket)
