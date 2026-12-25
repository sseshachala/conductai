"""Adoption metrics prewarm job (#2682): populates the cache, skips inactive workspaces, locks, fail-soft."""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest

from tests.guard.test_adoption_metrics import OTHER, WS, _ev, db  # noqa: F401 - db is a fixture


class _FakeRedis:
    def __init__(self):
        self.store, self.locks = {}, {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key] = (ttl, value)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.locks:
            return None
        self.locks[key] = ex
        return True


@pytest.fixture
def fake(monkeypatch):
    from app.modules.guard import adoption_metrics_cache as cache
    redis = _FakeRedis()
    monkeypatch.setattr(cache, "redis_client", lambda: redis)
    return redis


@pytest.fixture
def stub_session(monkeypatch):
    from app.modules.guard import adoption_metrics_prewarm as job

    class _S:
        def rollback(self): pass

    @contextmanager
    def session():
        yield _S()
    monkeypatch.setattr(job, "SessionLocal", session)
    monkeypatch.setattr(job, "set_workspace_rls", lambda db, ws: rls.append(ws))
    rls: list = []
    return rls


def test_job_populates_cache_for_each_window_with_ttl_above_interval(fake, stub_session, monkeypatch):
    from app.modules.guard import adoption_metrics_prewarm as job
    from app.modules.guard.adoption_metrics_constants import (
        CACHE_TTL_SECONDS, PREWARM_INTERVAL_SECONDS, PREWARM_WEEKS)
    monkeypatch.setattr(job, "compute_adoption_metrics", lambda db, ws, weeks: {"weeks": weeks})
    monkeypatch.setattr(job, "active_workspaces", lambda db: [str(WS)])
    summary = job.prewarm_once()
    assert summary == {"ran": True, "workspaces": 1, "ok": 1, "failed": 0}
    assert len(fake.store) == len(PREWARM_WEEKS)
    assert all(ttl == CACHE_TTL_SECONDS for ttl, _ in fake.store.values())
    assert CACHE_TTL_SECONDS > PREWARM_INTERVAL_SECONDS
    assert stub_session and set(stub_session) == {str(WS)}                 # RLS set for the workspace
    assert next(iter(fake.store.values()))[1].count("computed_at") == 1


def test_only_workspaces_with_recent_events_are_active(db):  # noqa: F811
    from app.modules.guard import adoption_metrics_prewarm as job
    # _ev dates from the fixed AS_OF; active_workspaces looks back from the real
    # clock, so shift both events to be relative to now.
    from datetime import datetime, timezone

    from tests.guard.test_adoption_metrics import AS_OF
    shift = (datetime.now(timezone.utc) - AS_OF).total_seconds() / 86400
    _ev(db, days_ago=1 - shift)                  # WS active (1 day ago)
    _ev(db, ws=OTHER, days_ago=30 - shift)       # OTHER inactive (older than 7 days)
    assert job.active_workspaces(db) == [str(WS)]


def test_lock_prevents_a_second_run(fake, stub_session, monkeypatch):
    from app.modules.guard import adoption_metrics_prewarm as job
    monkeypatch.setattr(job, "compute_adoption_metrics", lambda db, ws, weeks: {})
    monkeypatch.setattr(job, "active_workspaces", lambda db: [str(WS)])
    assert job.prewarm_once()["ran"] is True
    assert job.prewarm_once() == {"ran": False, "workspaces": 0, "ok": 0, "failed": 0}
    assert list(fake.locks.values()) == [600]


def test_error_in_one_workspace_does_not_stop_the_others(fake, stub_session, monkeypatch):
    from app.modules.guard import adoption_metrics_prewarm as job
    bad, good = "00000000-0000-0000-0000-000000000001", str(uuid.uuid4())

    def compute(db, ws, weeks):
        if ws == bad:
            raise RuntimeError("boom")
        return {}
    monkeypatch.setattr(job, "compute_adoption_metrics", compute)
    monkeypatch.setattr(job, "active_workspaces", lambda db: [bad, good])
    summary = job.prewarm_once()
    assert (summary["ok"], summary["failed"]) == (1, 1)
    assert any(good in key for key in fake.store)


def test_no_redis_means_no_run(monkeypatch):
    from app.modules.guard import adoption_metrics_cache as cache
    from app.modules.guard import adoption_metrics_prewarm as job

    def down():
        raise ConnectionError("down")
    monkeypatch.setattr(cache, "redis_client", down)
    assert job.prewarm_once()["ran"] is False


def test_worker_starts_the_prewarm_loop():
    import inspect
    from app import worker
    assert "adoption_prewarm_loop" in inspect.getsource(worker.main)
