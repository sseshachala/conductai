"""Gatekeeper Phase 1 usage rules against a disposable Postgres schema."""
import uuid
from datetime import datetime, timedelta, timezone

from app.modules.gatekeeper.rules import usage
from app.modules.gatekeeper.types import RuleContext
from tests.gatekeeper.phase1_db import (  # noqa: F401
    add_events,
    add_workspace,
    factory,
    pg_fixture,
)

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


def _ctx(db):
    return RuleContext(db, None, NOW, lambda m: {})


def _spread(n, start, minutes):
    return [start + timedelta(seconds=minutes * 60 * i / max(n, 1)) for i in range(n)]


def test_hourly_spike_absolute_and_relative(pg):
    old = NOW - timedelta(days=30)
    heavy = add_workspace(pg, name="Heavy", created_at=old, plan="team")
    agent = str(uuid.uuid4())
    add_events(pg, heavy, _spread(2100, NOW - timedelta(minutes=59), 58), agent=agent, cost=0.001)
    jumpy = add_workspace(pg, name="Jumpy", created_at=old, plan="team")
    add_events(pg, jumpy, _spread(24, NOW - timedelta(hours=25), 60 * 23))  # ~1/h baseline
    add_events(pg, jumpy, _spread(300, NOW - timedelta(minutes=50), 45))
    steady = add_workspace(pg, name="Steady", created_at=old, plan="team")
    add_events(pg, steady, _spread(24 * 300, NOW - timedelta(hours=25), 60 * 23))  # 300/h baseline
    add_events(pg, steady, _spread(320, NOW - timedelta(minutes=50), 45))
    with factory(pg)() as db:
        out = usage.usage_hourly_spike(_ctx(db))
    subjects = {(f.evidence["workspace_id"], f.evidence["agent_identity_id"]) for f in out}
    assert (heavy, None) in subjects and (heavy, agent) in subjects
    assert (jumpy, None) in subjects
    assert all(f.evidence["workspace_id"] != steady for f in out)
    assert all(f.severity == "warning" for f in out)


def test_new_workspace_heavy(pg):
    young = add_workspace(pg, name="Young", created_at=NOW - timedelta(hours=3))
    add_events(pg, young, _spread(600, NOW - timedelta(hours=2), 100))
    quiet = add_workspace(pg, name="Quiet", created_at=NOW - timedelta(hours=3))
    add_events(pg, quiet, _spread(20, NOW - timedelta(hours=2), 100))
    with factory(pg)() as db:
        out = usage.usage_new_workspace_heavy(_ctx(db))
    assert [f.evidence["workspace_id"] for f in out] == [young]


def test_trial_limit_hits(pg):
    trial = add_workspace(pg, name="T", created_at=NOW - timedelta(days=2), plan="free_trial")
    add_events(pg, trial, _spread(250, NOW - timedelta(minutes=50), 40), rule_id="trial-quota", decision="blocked")
    paid = add_workspace(pg, name="P", created_at=NOW - timedelta(days=2), plan="team")
    add_events(pg, paid, _spread(250, NOW - timedelta(minutes=50), 40), rule_id="rate-limit", decision="blocked")
    light = add_workspace(pg, name="L", created_at=NOW - timedelta(days=2), plan="free_trial")
    add_events(pg, light, _spread(5, NOW - timedelta(minutes=50), 40), rule_id="rate-limit", decision="blocked")
    with factory(pg)() as db:
        out = usage.usage_trial_limit_hits(_ctx(db))
    assert [(f.evidence["workspace_id"], f.severity) for f in out] == [(trial, "critical")]


def test_benign_usage_no_findings(pg):
    ws = add_workspace(pg, name="Normal", created_at=NOW - timedelta(days=10), plan="team")
    add_events(pg, ws, _spread(25 * 50, NOW - timedelta(hours=25), 60 * 25 - 1), cost=0.002)
    with factory(pg)() as db:
        ctx = _ctx(db)
        assert usage.usage_hourly_spike(ctx) == []
        assert usage.usage_new_workspace_heavy(ctx) == []
        assert usage.usage_trial_limit_hits(ctx) == []
