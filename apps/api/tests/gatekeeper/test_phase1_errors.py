"""Gatekeeper Phase 1 error/fuzzing rules over the per-minute HTTP counters."""
from datetime import datetime, timezone

import fakeredis

from app.modules.gatekeeper import constants as K
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.rules import errors
from app.modules.gatekeeper.types import RuleContext

NOW = datetime(2026, 12, 21, 3, 7, tzinfo=timezone.utc)


def _ctx(fields_by_minute_ago: dict[int, dict[str, int]]):
    r = fakeredis.FakeRedis()
    end = int(NOW.timestamp() // 60)
    for ago, fields in fields_by_minute_ago.items():
        for k, v in fields.items():
            r.hincrby(f"{K.REDIS_HTTP_PREFIX}:{end - ago}", k, v)
    return RuleContext(None, r, NOW, lambda m: http_counts(r, NOW, m))


def test_5xx_warning_then_critical_from_short_burst():
    old = {10: {"s:500": 6, "p:POST /v1/messages:500": 6}, 12: {"s:502": 6}}
    out = errors.errors_server_errors(_ctx(old))
    assert [f.severity for f in out] == ["warning"]
    burst = {1: {"s:503": 30}}
    assert errors.errors_server_errors(_ctx(burst))[0].severity == "critical"


def test_old_5xx_outside_window_ignored():
    assert errors.errors_server_errors(_ctx({20: {"s:500": 100}})) == []


def test_route_5xx_groups_statuses_per_template():
    ctx = _ctx({2: {"p:POST /v1/messages:500": 3, "p:POST /v1/messages:502": 3, "p:GET /guard/events:500": 2}})
    out = errors.errors_route_5xx(ctx)
    assert [f.evidence["route"] for f in out] == ["POST /v1/messages"]
    assert out[0].evidence["count"] == 6


def test_validation_surge_and_top_routes():
    ctx = _ctx({3: {"s:422": 120, "p:POST /guard/trial/provision:422": 120}})
    out = errors.errors_validation_surge(ctx)
    assert out[0].severity == "warning"
    assert out[0].evidence["top_routes"] == {"POST /guard/trial/provision": 120}


def test_404_scan_needs_volume_and_breadth():
    narrow = {1: {"s:404": 500, "p:GET /guard/join/*:404": 500}}
    assert errors.errors_not_found_scan(_ctx(narrow)) == []
    wide = {1: {"s:404": 250, **{f"p:GET /x{i}:404": 10 for i in range(25)}}}
    out = errors.errors_not_found_scan(_ctx(wide))
    assert out[0].evidence["distinct_templates"] == 25


def test_benign_traffic_no_findings():
    ctx = _ctx({m: {"total": 200, "s:401": 3, "s:404": 2, "s:422": 1, "p:GET /x:404": 2} for m in range(15)})
    for fn in (errors.errors_server_errors, errors.errors_route_5xx,
               errors.errors_validation_surge, errors.errors_not_found_scan):
        assert fn(ctx) == []


def test_fingerprint_stable_within_15_min_bucket():
    a = errors.errors_validation_surge(_ctx({1: {"s:422": 150}}))[0].fingerprint
    assert a.endswith("2026122103" + "0")
