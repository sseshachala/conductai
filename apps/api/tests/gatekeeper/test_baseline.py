"""Gatekeeper Phase 3: baseline math and Redis store."""
import random
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest

from app.modules.gatekeeper import baseline
from app.modules.gatekeeper import baseline_constants as B

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)   # Monday 03:00 UTC
H = 3600


def _fill(r, metric, hours, fn, end=NOW):
    """Record ``hours`` hourly samples before ``end``: fn(bucket_datetime) -> value."""
    e = baseline.bucket_start(end)
    for i in range(hours, 0, -1):
        b = e - i * H
        baseline.record(r, metric, b, fn(datetime.fromtimestamp(b, tz=timezone.utc)))


def _busy(dt):
    return dt.weekday() < 5 and 9 <= dt.hour < 18


# --- pure math -------------------------------------------------------------

def test_median_and_mad():
    assert baseline.median([]) == 0.0
    assert baseline.median([3, 1, 2]) == 2
    assert baseline.median([4, 1, 2, 3]) == 2.5
    assert baseline.mad([1, 1, 2, 2, 4, 6, 9]) == 1


def test_spread_floors():
    assert baseline.spread_for([0, 0, 0], 0) == B.MIN_SPREAD
    assert baseline.spread_for([100] * 5, 100) == 25.0            # relative floor beats sqrt(100)=10
    assert baseline.spread_for([4] * 5, 4) == 2.0                 # Poisson floor sqrt(4)
    assert baseline.spread_for([10, 50, 90], 50) == pytest.approx(B.MAD_SCALE * 40)


def test_method_selection_and_cold_start():
    a = baseline.assess_samples(50, [], [], [1.0] * 10)
    assert a.cold_start and a.score == 0 and a.method == B.METHOD_COLD
    assert baseline.assess_samples(50, [], [], [1.0] * 24).method == B.METHOD_RECENT
    assert baseline.assess_samples(50, [], [1, 1, 1], [1.0] * 24).method == B.METHOD_DAILY
    a = baseline.assess_samples(50, [1, 1, 1], [9, 9, 9], [9.0] * 24)
    assert a.method == B.METHOD_WEEKLY and a.expected == 1 and a.score == 49


def test_hour_of_week_slots():
    assert baseline.hour_of_week(baseline.bucket_start(NOW)) == 3            # Monday 03:00
    assert baseline.hour_of_week(baseline.bucket_start(NOW - timedelta(hours=4))) == 167  # Sunday 23:00
    assert baseline.bucket_start(NOW + timedelta(minutes=59)) == baseline.bucket_start(NOW)


# --- store -----------------------------------------------------------------

def test_record_is_idempotent_per_bucket():
    r = fakeredis.FakeRedis()
    b = baseline.bucket_start(NOW) - H
    for _ in range(12):                      # the loop runs every 5 min
        assert baseline.record(r, "m", b + 600, 7)
    weekly, daily, recent = baseline.history(r, "m", NOW)
    assert recent == [7.0] and weekly == [] and daily == []
    assert baseline.recorded_value(r, "m", b) == 7.0
    assert r.ttl(f"{B.REDIS_BASELINE_PREFIX}:m:recent") > 0


def test_old_samples_pruned_and_current_bucket_excluded():
    r = fakeredis.FakeRedis()
    e = baseline.bucket_start(NOW)
    baseline.record(r, "m", e - 49 * 86400, 5)            # same slot, beyond weekly retention
    baseline.record(r, "m", e - 7 * 86400, 5)              # pruning happens on this write
    baseline.record(r, "m", e, 99)                          # the bucket being assessed
    weekly, _, recent = baseline.history(r, "m", e)
    assert weekly == [5.0] and 99.0 not in recent
    assert len(r.hkeys(f"{B.REDIS_BASELINE_PREFIX}:m:how:3")) == 2


def test_steady_series():
    r = fakeredis.FakeRedis()
    _fill(r, "m", 28 * 24, lambda dt: 100)
    a = baseline.assess(r, "m", 100, NOW)
    assert not a.cold_start and a.method == B.METHOD_WEEKLY and a.samples == 4
    assert a.score == 0
    assert baseline.assess(r, "m", 140, NOW).score < 4
    assert baseline.assess(r, "m", 300, NOW).score > 4


def test_weekly_seasonality_peaks_do_not_flag_but_off_hours_spike_does():
    r = fakeredis.FakeRedis()
    _fill(r, "m", 28 * 24, lambda dt: 1000 if _busy(dt) else 100)
    busy = NOW.replace(hour=10)                             # Monday 10:00, normally 1000
    _fill(r, "m", 7, lambda dt: 1000 if _busy(dt) else 100, end=busy)
    assert baseline.assess(r, "m", 1000, busy).score == 0
    assert baseline.assess(r, "m", 1000, NOW).score > 4     # 1000 at 03:00 is not normal


def test_noisy_series_has_no_false_positives():
    rng = random.Random(42)
    r = fakeredis.FakeRedis()

    def noisy(dt):
        return round((1000 if _busy(dt) else 100) * rng.uniform(0.7, 1.3))
    _fill(r, "m", 28 * 24, noisy)
    e = baseline.bucket_start(NOW)
    flagged = []
    for i in range(7 * 24):                                 # a fifth week from the same distribution
        b = e + i * H
        v = noisy(datetime.fromtimestamp(b, tz=timezone.utc))
        a = baseline.observe(r, "m", b, v)
        if a.score > 4:
            flagged.append((b, v, a))
    assert flagged == []


def test_cold_start_then_recent_then_weekly():
    r = fakeredis.FakeRedis()
    _fill(r, "m", 10, lambda dt: 1)
    assert baseline.assess(r, "m", 30, NOW).cold_start
    r2 = fakeredis.FakeRedis()
    _fill(r2, "m", 30, lambda dt: 1)
    a = baseline.assess(r2, "m", 30, NOW)
    assert a.method == B.METHOD_RECENT and a.score > 4


def test_redis_down_returns_none():
    class Down:
        def __getattr__(self, name):
            def boom(*a, **k):
                raise ConnectionError("down")
            return boom
    assert baseline.record(Down(), "m", NOW, 1) is False
    assert baseline.assess(Down(), "m", 1, NOW) is None
    assert baseline.observe(Down(), "m", NOW, 1) is None
    assert baseline.recorded_value(Down(), "m", NOW) is None
    assert baseline.assess(None, "m", 1, NOW) is None
