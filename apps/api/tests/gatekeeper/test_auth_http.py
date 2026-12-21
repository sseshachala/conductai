"""Gatekeeper Phase 2 auth.* rules over Redis counters.

Counters are written through the real RequestMetricsMiddleware._record so the
route templates (including NUL-byte paths) match what production produces.
"""
from contextlib import contextmanager
from datetime import datetime, timezone

import fakeredis
import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.middleware.request_metrics import RequestMetricsMiddleware
from app.modules.gatekeeper import denials, runner
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.registry import all_rules
from app.modules.gatekeeper.rules import auth_http
from app.modules.gatekeeper.types import RuleContext

HTTP_RULES = [auth_http.failed_auth_burst, auth_http.webhook_signature_failures,
              auth_http.trial_probe, auth_http.permission_denials, auth_http.probe_limiter_trips]


@pytest.fixture()
def server():
    return fakeredis.FakeServer()


@pytest.fixture()
def r(server):
    return fakeredis.FakeRedis(server=server)


async def _hit(server, method, path, status, n=1):
    mw = RequestMetricsMiddleware(app=None, redis_factory=lambda: fakeredis.FakeAsyncRedis(server=server))
    for _ in range(n):
        await mw._record(method, path, status)


def _ctx(r):
    now = datetime.now(timezone.utc)
    return RuleContext(db=None, redis=r, now=now, http_counts=lambda m: http_counts(r, now, m))


def _run_all(r):
    ctx = _ctx(r)
    return [f for fn in HTTP_RULES for f in fn(ctx)]


def _assert_safe(findings):
    for f in findings:
        blob = f"{f.detail} {f.evidence}"
        assert "@" not in blob and "\x00" not in blob


def test_rules_registered():
    ids = {x.id for x in all_rules()}
    assert {"auth.failed_auth_burst", "auth.webhook_signature_failures", "auth.trial_probe",
            "auth.permission_denials", "auth.probe_limiter_trips", "auth.new_admin",
            "auth.new_credentials", "auth.external_invites"} <= ids


@pytest.mark.asyncio
async def test_replay_2026_12_20_webhook_forgery(server, r):
    # Many unsigned POST /webhooks/clerk deliveries, all rejected 400 by signature check.
    await _hit(server, "POST", "/webhooks/clerk", 400, n=40)
    out = auth_http.webhook_signature_failures(_ctx(r))
    assert len(out) == 1
    f = out[0]
    assert f.severity == "warning" and f.evidence["route"] == "POST /webhooks/clerk"
    assert f.evidence["count_15m"] == 40 and f.evidence["status_mix"] == {"400": 40}
    await _hit(server, "POST", "/webhooks/clerk", 400, n=20)
    assert auth_http.webhook_signature_failures(_ctx(r))[0].severity == "critical"
    _assert_safe(out)


@pytest.mark.asyncio
async def test_replay_2026_12_21_join_fuzzing(server, r):
    await _hit(server, "GET", "/guard/join", 405, n=10)
    await _hit(server, "POST", "/guard/join", 422, n=12)
    await _hit(server, "POST", "/guard/join/admin", 404, n=5)
    await _hit(server, "POST", "/guard/join\x00", 422, n=4)      # NUL-byte path -> "/guard/*"
    await _hit(server, "POST", "/guard/trial/provision", 422, n=3)
    await _hit(server, "POST", "/guard/join", 429, n=50)          # limiter answers: not counted
    out = auth_http.trial_probe(_ctx(r))
    assert len(out) == 1
    f = out[0]
    assert f.evidence["count_15m"] == 34
    assert f.evidence["status_mix"] == {"405": 10, "422": 19, "404": 5}
    assert "POST /guard/*" in f.evidence["routes"]
    _assert_safe(out)


@pytest.mark.asyncio
async def test_benign_hour_does_not_alert(server, r):
    await _hit(server, "GET", "/guard/config", 401, n=8)          # expired sessions
    await _hit(server, "GET", "/projects/abc", 403, n=2)
    await _hit(server, "POST", "/webhooks/clerk", 400, n=1)       # one real misdelivery
    await _hit(server, "POST", "/guard/join", 422, n=3)           # typo'd invite codes
    await _hit(server, "GET", "/guard/policies", 200, n=500)
    for _ in range(3):
        denials.record_denial(permission="guard.policies.edit", redis=r)
    assert _run_all(r) == []


@pytest.mark.asyncio
async def test_failed_auth_route_and_global(server, r):
    await _hit(server, "POST", "/guard/events", 401, n=35)
    out = auth_http.failed_auth_burst(_ctx(r))
    assert [f.title for f in out] == ["Failed-auth surge on POST /guard/events"]
    await _hit(server, "GET", "/guard/config", 403, n=30)
    out = auth_http.failed_auth_burst(_ctx(r))
    assert any(f.fingerprint.startswith("global:") for f in out)
    assert len({f.fingerprint for f in out}) == len(out)


def test_permission_denials_counter_and_rule(r, monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)
    for _ in range(25):
        denials.record_denial(permission="platform.members.manage", redis=r)
    denials.record_denial(reason="not_member", redis=r)
    out = auth_http.permission_denials(_ctx(r))
    assert len(out) == 1 and out[0].severity == "warning"
    assert out[0].evidence["top"]["perm:platform.members.manage"] == 25
    assert out[0].evidence["count_15m"] == 26


def test_record_denial_disabled_and_fail_open(monkeypatch):
    class Broken:
        def pipeline(self, **_):
            raise ConnectionError("down")
    monkeypatch.setattr(settings, "gatekeeper_enabled", False)
    denials.record_denial(permission="x", redis=Broken())  # no-op, no raise
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)
    monkeypatch.setattr(denials, "_skip_until", 0.0)
    denials.record_denial(permission="x", redis=Broken())  # swallowed
    assert denials._skip_until > 0
    monkeypatch.setattr(denials, "_skip_until", 0.0)


def test_check_permission_counts_denials(r, monkeypatch):
    from app.core.auth import check_permission
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)
    monkeypatch.setattr(denials, "_skip_until", 0.0)
    monkeypatch.setattr(denials, "_redis", lambda: r)
    with pytest.raises(HTTPException) as e:
        check_permission(user_id="u1", workspace_id="not-a-uuid", credentials=None, db=None,
                         permission="guard.policies.edit")
    assert e.value.status_code == 403
    counts = denials.denial_counts(r, datetime.now(timezone.utc), 1)
    assert counts == {"total": 1, "reason:invalid_workspace": 1}


def test_probe_limiter_trips(r):
    assert auth_http.probe_limiter_trips(_ctx(r)) == []
    for k in ("aaaa1111bbbb2222", "cccc3333dddd4444"):
        r.set(f"probe_burst:blocked:{k}", "1", ex=900)
    r.set("probe_burst:alerted:aaaa1111bbbb2222", "1", ex=900)
    out = auth_http.probe_limiter_trips(_ctx(r))
    assert len(out) == 1 and out[0].severity == "warning"
    assert out[0].evidence == {"blocked": 2, "unalerted": 1, "sample_keys": ["aaaa1111", "cccc3333"]}


@pytest.mark.asyncio
async def test_runner_alerts_webhook_replay_once(server, r):
    @contextmanager
    def _db():
        yield None
    await _hit(server, "POST", "/webhooks/clerk", 400, n=12)
    rules = [x for x in all_rules() if x.id.startswith("auth.") and x.fn in HTTP_RULES]
    sent = []
    s1 = runner.run_once(_db, redis=r, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    s2 = runner.run_once(_db, redis=r, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    assert s1["alerted"] == 1 and s1["rule_errors"] == 0 and s2["alerted"] == 0
    assert "POST /webhooks/clerk" in sent[0]["text"]
