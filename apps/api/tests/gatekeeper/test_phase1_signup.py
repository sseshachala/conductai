"""Gatekeeper Phase 1 signup rules: incident replay, benign day, counter hooks."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import fakeredis
import pytest

from app.core.config import settings
from app.modules import signup_notify
from app.modules import signup_notify_constants as SN
from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper import runner, signup_counters
from app.modules.gatekeeper.registry import all_rules
from app.modules.gatekeeper.rules import signup
from app.modules.gatekeeper.types import RuleContext
from tests.gatekeeper.phase1_db import (  # noqa: F401
    add_events,
    add_workspace,
    factory,
    pg_fixture,
)

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)


def _signup_rules():
    return [r for r in all_rules() if r.id.startswith("signup.")]


def _run(engine, redis):
    sent = []
    findings = []
    orig = runner.log.warning

    def capture(event, **kw):
        if event == "gatekeeper.finding":
            findings.append(kw)
        return orig(event, **kw)

    runner.log.warning = capture
    try:
        runner.run_once(factory(engine), redis=redis, now=NOW, rules=_signup_rules(),
                        alert=lambda **kw: sent.append(kw) or True)
    finally:
        runner.log.warning = orig
    return findings, sent


def test_incident_replay_30_workspaces_34_minutes_is_critical(pg):
    r = fakeredis.FakeRedis()
    for i in range(30):
        t = NOW - timedelta(minutes=34) + timedelta(seconds=68 * i)
        add_workspace(pg, name=["Acme", "acme", "ACME "][i % 3], created_at=t)
        signup_counters.record_domain(C.SIGNUP_KIND_CREATED, "euploading.com", redis=r, now=t.timestamp())
    for i in range(15):  # the bot keeps trying after the domain is blocked
        signup_counters.record_domain(C.SIGNUP_KIND_BLOCKED, "euploading.com", redis=r,
                                      now=(NOW - timedelta(minutes=i)).timestamp())
    findings, sent = _run(pg, r)
    crit = {f["rule_id"] for f in findings if f["severity"] == "critical"}
    assert crit >= {"signup.spike", "signup.domain_repeat", "signup.disposable_domain", "signup.name_repeat"}
    assert len(sent) == 1 and "euploading.com" in sent[0]["text"]
    for f in findings:  # no addresses, only domains / counts
        assert "@" not in str(f["evidence"]) and "@" not in f["title"]


def test_benign_day_produces_no_alerts(pg):
    r = fakeredis.FakeRedis()
    domains = ["gmail.com", "gmail.com", "outlook.com", "acme-robotics.io", "b2bsphere.com", "initech.dev"]
    names = ["Engineering", "Engineering", "Engineering", "Acme Robotics", "Platform", "Initech"]
    for i, (d, n) in enumerate(zip(domains, names)):
        t = NOW - timedelta(minutes=55 - i * 9)
        add_workspace(pg, name=n, created_at=t, plan="free_trial")
        signup_counters.record_domain(C.SIGNUP_KIND_CREATED, d, redis=r, now=t.timestamp())
    for h in range(2, 24, 4):  # earlier in the day, all used
        ws = add_workspace(pg, name=f"Team {h}", created_at=NOW - timedelta(hours=h))
        add_events(pg, ws, [NOW - timedelta(hours=h) + timedelta(minutes=5)])
    findings, sent = _run(pg, r)
    assert not sent
    assert not [f for f in findings if f["severity"] != "info"]


def test_blocked_attempts_below_threshold_are_info(pg):
    r = fakeredis.FakeRedis()
    for _ in range(3):
        signup_counters.record_domain(C.SIGNUP_KIND_BLOCKED, "mailinator.com", redis=r, now=NOW.timestamp())
    with factory(pg)() as db:
        out = signup.signup_disposable_domain(RuleContext(db, r, NOW, lambda m: {}))
    assert [f.severity for f in out] == ["info"]


def test_unused_new_workspaces_info_count_only(pg):
    add_workspace(pg, name="Ghost", created_at=NOW - timedelta(days=2))
    used = add_workspace(pg, name="Busy", created_at=NOW - timedelta(days=2))
    add_events(pg, used, [NOW - timedelta(days=1)])
    add_workspace(pg, name="Fresh", created_at=NOW - timedelta(hours=2))
    with factory(pg)() as db:
        out = signup.signup_unused_new_workspaces(RuleContext(db, None, NOW, lambda m: {}))
    assert len(out) == 1 and out[0].severity == "info" and out[0].evidence == {"count": 1}


def test_name_masks_email_addresses():
    assert signup._safe_name("bob@" + "example.com") == "*@example.com"


def test_domain_counts_window_and_ttl():
    r = fakeredis.FakeRedis()
    signup_counters.record_domain("created", "Old.COM", redis=r, now=(NOW - timedelta(hours=2)).timestamp())
    signup_counters.record_domain("created", "new.com", redis=r, now=NOW.timestamp())
    assert signup_counters.domain_counts(r, NOW, "created", 60) == {"new.com": 1}
    assert 0 < max(r.ttl(k) for k in r.scan_iter()) <= C.SIGNUP_COUNTER_TTL_SECONDS


def test_counter_disabled_and_redis_failure_never_raise(monkeypatch):
    class Boom:
        def pipeline(self, **kw):
            raise ConnectionError("down")
    signup_counters.record_domain("created", "x.com", redis=Boom())
    monkeypatch.setattr(settings, "gatekeeper_enabled", False)
    r = fakeredis.FakeRedis()
    signup_counters.record_domain("created", "x.com", redis=r)
    assert not r.keys()


def test_signup_notify_hook_records_domain_only(monkeypatch):
    r = fakeredis.FakeRedis()
    monkeypatch.setattr(signup_counters, "_client", r)
    monkeypatch.setattr(settings, "signup_notify_emails", "")
    info = signup_notify.SignupInfo("ws", "someone@" + "euploading.com", "Acme", SN.SOURCE_CLI_TRIAL, NOW, None)
    signup_notify.send_queued_signups(SimpleNamespace(info={SN.SESSION_INFO_KEY: [info]}))
    counts = signup_counters.domain_counts(r, datetime.now(timezone.utc), C.SIGNUP_KIND_CREATED, 10)
    assert counts == {"euploading.com": 1}
    assert all(b"@" not in k for k in r.scan_iter())


def test_trial_blocked_hook_records_blocked_kind(monkeypatch):
    from app.modules.guard.routers import trial
    r = fakeredis.FakeRedis()
    monkeypatch.setattr(signup_counters, "_client", r)
    trial._record_blocked_domain("euploading.com")
    assert signup_counters.domain_counts(r, datetime.now(timezone.utc), C.SIGNUP_KIND_BLOCKED, 10) == {
        "euploading.com": 1}
