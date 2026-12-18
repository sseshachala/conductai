"""Adoption metrics response cache, MATERIALIZED scan and prefix guard (#2682)."""
from __future__ import annotations

import re
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

WS_A, WS_B = str(uuid.uuid4()), str(uuid.uuid4())


class _FakeRedis:
    store: dict = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        assert ttl == 900
        self.store[key] = value


@pytest.fixture
def api(monkeypatch):
    from app.core.auth import get_workspace_id
    from app.core.database import get_db
    from app.modules.guard import adoption_metrics_cache as cache
    from app.modules.guard.routers import adoption_metrics as module

    _FakeRedis.store = {}
    monkeypatch.setattr(cache, "redis_client", lambda: _FakeRedis())
    calls = []
    monkeypatch.setattr(module, "compute_adoption_metrics",
                        lambda db, ws, weeks: calls.append((str(ws), weeks)) or {"metrics_version": 2, "ws": str(ws)})
    app = FastAPI()
    app.include_router(module.router)
    route = next(r for r in module.router.routes if getattr(r, "path", "") == "/guard/metrics/adoption")
    permission = next(d.call for d in route.dependant.dependencies
                      if getattr(d.call, "__conduct_permission__", None))
    state = {"ws": WS_A, "allowed": True}

    def perm():
        if not state["allowed"]:
            raise HTTPException(status_code=403, detail="forbidden")
        return "ok"

    app.dependency_overrides[get_workspace_id] = lambda: state["ws"]
    app.dependency_overrides[permission] = perm
    app.dependency_overrides[get_db] = lambda: None
    return TestClient(app), calls, state


def test_second_call_is_served_from_cache_with_computed_at(api):
    client, calls, _ = api
    first = client.get("/guard/metrics/adoption?weeks=4").json()
    second = client.get("/guard/metrics/adoption?weeks=4").json()
    assert (first["cached"], second["cached"]) == (False, True)
    assert first["computed_at"] == second["computed_at"] and len(calls) == 1
    assert client.get("/guard/metrics/adoption?weeks=8").json()["cached"] is False   # key includes weeks


def test_cache_is_per_workspace(api):
    client, calls, state = api
    client.get("/guard/metrics/adoption")
    state["ws"] = WS_B
    other = client.get("/guard/metrics/adoption").json()
    assert other["cached"] is False and other["ws"] == WS_B and [c[0] for c in calls] == [WS_A, WS_B]
    assert all(WS_A in k or WS_B in k for k in _FakeRedis.store) and len(_FakeRedis.store) == 2


def test_denied_caller_never_reads_the_cache(api):
    client, calls, state = api
    client.get("/guard/metrics/adoption")             # warm A
    state["allowed"] = False
    assert client.get("/guard/metrics/adoption").status_code == 403
    assert len(calls) == 1


def test_falls_back_to_in_process_cache_when_redis_is_down(api, monkeypatch):
    from app.modules.guard import adoption_metrics_cache as cache
    client, calls, _ = api
    cache.clear_local_for_tests()

    def down():
        raise ConnectionError("down")
    monkeypatch.setattr(cache, "redis_client", down)
    assert client.get("/guard/metrics/adoption").json()["cached"] is False
    assert client.get("/guard/metrics/adoption").json()["cached"] is True and len(calls) == 1
    cache.clear_local_for_tests()


def test_scan_is_materialized_and_regex_is_prefix_guarded():
    import datetime as dt
    from app.modules.guard.adoption_metrics_scan import scan_cte
    from app.modules.guard.verification import VERIFY_SESSION_PATTERN, VERIFY_SESSION_PREFIX
    import sqlalchemy as sa
    cte = scan_cte(uuid.uuid4(), dt.datetime.now(dt.timezone.utc), dt.datetime.now(dt.timezone.utc))
    sql = str(sa.select(cte.c.id).compile(dialect=postgresql.dialect()))
    assert "scan AS MATERIALIZED" in sql and "LIKE" in sql and sql.index("LIKE") < sql.index("~")
    assert VERIFY_SESSION_PATTERN.startswith("^" + VERIFY_SESSION_PREFIX)
    canary = VERIFY_SESSION_PREFIX + "1a2b-4c3d-9e4f-0123456789ab"
    assert re.match(VERIFY_SESSION_PATTERN, canary) and canary.startswith(VERIFY_SESSION_PREFIX)
