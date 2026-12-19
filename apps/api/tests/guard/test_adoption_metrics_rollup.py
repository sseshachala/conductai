"""Daily rollup (#2682): parity with the raw path, resumable idempotent job, flag, RLS tenant isolation."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, text

from tests.guard.test_adoption_metrics import AS_OF, CANARY, OTHER, WS, _ev, db  # noqa: F401 - db is a fixture


def _scenario(db):
    """Events spanning week boundaries, a synthetic-only agent, unattributed rows, retention cohorts."""
    from app.modules.guard.models import GuardAuditEvent, GuardMemberConfig
    db.add_all([GuardMemberConfig(workspace_id=WS, clerk_user_id=u, member_token="t" + u, active=True,
                                  assigned_by="user") for u in ("alice", "bob", "cy", "kept")])
    db.commit()
    boundary = 2.5                                          # Mon 2026-12-14 00:00 UTC exactly
    _ev(db, user="alice", days_ago=boundary)                # first instant of the week
    _ev(db, user="alice", days_ago=boundary + 1 / 86400)    # last second of the previous week
    _ev(db, user="alice", tool="cursor", days_ago=0.2)
    _ev(db, user="bob", decision="blocked", days_ago=1.5)
    _ev(db, user="bob", decision="approved", days_ago=1.4)
    _ev(db, user="bob", decision="error", days_ago=1.3)
    _ev(db, user=None, days_ago=0.4)                        # unattributed
    _ev(db, user="syn", session=CANARY, days_ago=3)         # synthetic-only agent
    _ev(db, user="cy", meta={"verification": {"installation_id": "x" * 64}}, days_ago=4)
    _ev(db, user="kept", days_ago=20); _ev(db, user="kept", days_ago=12)   # retained (day 8)
    _ev(db, user="gone", days_ago=20); _ev(db, user="gone", days_ago=19)   # not retained
    _ev(db, user="new", days_ago=3)                                        # immature
    _ev(db, user="old", days_ago=9, source="gateway", decision="warned")
    db.add(GuardAuditEvent(id=uuid.uuid4(), workspace_id=WS, ai_tool="claude-code", source="hook",
                           decision="blocked", rule_id="guard-unavailable", clerk_user_id="bob",
                           ts=AS_OF - timedelta(days=2)))
    db.commit()


def _both(db, weeks=4):
    from app.modules.guard.adoption_metrics import compute_adoption_metrics
    raw = compute_adoption_metrics(db, WS, weeks=weeks, as_of=AS_OF, use_rollup=False)
    rolled = compute_adoption_metrics(db, WS, weeks=weeks, as_of=AS_OF, use_rollup=True)
    return raw, rolled


def _comparable(out):
    return {k: v for k, v in out.items() if k != "data_source"}


def _build(db, budget=1000):
    from app.modules.guard.adoption_metrics_rollup_job import process_workspace
    return process_workspace(db, WS, AS_OF, budget)


def test_rollup_matches_raw_across_boundaries_synthetic_unattributed_and_cohorts(db):
    _scenario(db)
    _build(db)
    raw, rolled = _both(db)
    assert (raw["data_source"], rolled["data_source"]) == ("raw", "rollup")
    assert _comparable(rolled) == _comparable(raw)
    week = {w["week_start"]: w for w in raw["weekly_active_protected_agents"]}
    assert week["2026-12-14"]["unattributed_events"] == 1 and sum(w["synthetic_agents"] for w in week.values()) >= 2
    assert raw["retention"]["mature_cohort_agents"] >= 2 and raw["retention"]["retained_agents"] == 1


def test_late_usage_row_is_picked_up_by_refinalising_the_day(db):
    from app.modules.guard.adoption_metrics_rollup_write import finalize_day
    from app.modules.guard.models import GuardAuditEvent, GuardEventUsage
    _scenario(db)
    _build(db)
    event = GuardAuditEvent(id=uuid.uuid4(), workspace_id=WS, ai_tool="claude-code", source="hook",
                            decision="allowed", clerk_user_id="late", ts=AS_OF - timedelta(days=1.2))
    db.add(event); db.commit()
    finalize_day(db, WS, (AS_OF - timedelta(days=1.2)).date()); db.commit()          # day sealed without usage
    db.add(GuardEventUsage(id=uuid.uuid4(), workspace_id=WS, event_id=event.id, event_entry_hash="x",
                           recorded_at=AS_OF - timedelta(hours=1), execution_status="timeout", usage_hash="h"))
    db.commit()
    raw, stale = _both(db)
    assert raw["reliability"]["tool_timeouts"] == stale["reliability"]["tool_timeouts"] + 1   # rollup is stale
    finalize_day(db, WS, (AS_OF - timedelta(days=1.2)).date()); db.commit()                    # nightly re-derivation
    raw, fresh = _both(db)
    assert _comparable(fresh) == _comparable(raw)


def test_backfill_is_bounded_resumable_and_idempotent(db):
    from app.modules.guard.adoption_metrics_rollup_job import process_workspace
    _scenario(db)
    first = process_workspace(db, WS, AS_OF, 3)
    cursor = db.execute(text("SELECT backfilled_through FROM guard_adoption_rollup_state")).scalar()
    assert first == 3 and cursor is not None
    process_workspace(db, WS, AS_OF, 1000)                         # resumes from the cursor
    rows = db.execute(text("SELECT count(*) FROM guard_adoption_daily")).scalar()
    process_workspace(db, WS, AS_OF, 1000)                         # nothing new; nightly pass reruns safely
    process_workspace(db, WS, AS_OF + timedelta(minutes=5), 1000)
    assert db.execute(text("SELECT count(*) FROM guard_adoption_daily")).scalar() == rows
    assert db.execute(text("SELECT backfilled_through FROM guard_adoption_rollup_state")).scalar() == (
        AS_OF.date() - timedelta(days=1))
    raw, rolled = _both(db)
    assert _comparable(rolled) == _comparable(raw)


def test_parity_helper_reports_matches_and_not_ready(db):
    from app.modules.guard.adoption_metrics_rollup_parity import differing_sections
    _scenario(db)
    assert differing_sections(db, WS, 4, AS_OF) is None            # not backfilled yet
    _build(db)
    assert differing_sections(db, WS, 4, AS_OF) == []


def test_not_ready_rollup_falls_back_to_raw(db):
    _scenario(db)
    from app.modules.guard.adoption_metrics import compute_adoption_metrics
    out = compute_adoption_metrics(db, WS, weeks=4, as_of=AS_OF, use_rollup=True)
    assert out["data_source"] == "raw"                              # no cursor yet


def test_flag_default_is_on_and_controls_the_path(db, monkeypatch):
    from app.core.config import Settings, settings
    from app.modules.guard.adoption_metrics import compute_adoption_metrics
    _scenario(db)
    _build(db)
    assert Settings.model_fields["guard_adoption_rollup_enabled"].default is True
    monkeypatch.setattr(settings, "guard_adoption_rollup_enabled", True)
    assert compute_adoption_metrics(db, WS, weeks=4, as_of=AS_OF)["data_source"] == "rollup"
    monkeypatch.setattr(settings, "guard_adoption_rollup_enabled", False)
    assert compute_adoption_metrics(db, WS, weeks=4, as_of=AS_OF)["data_source"] == "raw"


def test_rollup_is_tenant_scoped(db):
    from app.modules.guard.adoption_metrics_rollup_job import process_workspace
    db.execute(text("INSERT INTO workspaces (id, name, created_at, updated_at, is_approved, plan) "
                    "VALUES (:i, 'b', :c, :c, true, 'free')"), {"i": str(OTHER), "c": AS_OF - timedelta(days=30)})
    db.commit()
    _ev(db, user="zed", ws=OTHER, days_ago=1.5)
    _ev(db, user="alice", days_ago=1.5)
    process_workspace(db, WS, AS_OF, 1000)
    process_workspace(db, OTHER, AS_OF, 1000)
    actors = lambda ws: {r[0] for r in db.execute(text(  # noqa: E731
        "SELECT actor FROM guard_adoption_daily WHERE workspace_id = :w"), {"w": str(ws)})}
    assert actors(WS) == {"alice"} and actors(OTHER) == {"zed"}


class _FakeRedis:
    def __init__(self):
        self.locks = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.locks:
            return None
        self.locks[key] = ex
        return True


def test_tick_lock_and_fail_soft_per_workspace(monkeypatch):
    from app.modules.guard import adoption_metrics_cache as cache
    from app.modules.guard import adoption_metrics_rollup_job as job
    from contextlib import contextmanager
    redis = _FakeRedis()
    monkeypatch.setattr(cache, "redis_client", lambda: redis)
    seen = []

    @contextmanager
    def session():
        yield object()
    monkeypatch.setattr(job, "SessionLocal", session)
    monkeypatch.setattr(job, "active_workspaces", lambda db: ["bad", "good"])

    def process(db, ws, now, budget):
        seen.append((ws, budget))
        if ws == "bad":
            raise RuntimeError("boom")
        return 5
    monkeypatch.setattr(job, "process_workspace", process)
    first = job.rollup_tick()
    assert first == {"ran": True, "workspaces": 2, "days": 5, "failed": 1} and [w for w, _ in seen] == ["bad", "good"]
    assert job.rollup_tick()["ran"] is False                        # lock holds
    assert seen[1][1] == 30                                         # per-tick budget constant


def test_tick_budget_stops_after_the_cap(monkeypatch):
    from app.modules.guard import adoption_metrics_cache as cache
    from app.modules.guard import adoption_metrics_rollup_job as job
    from contextlib import contextmanager
    monkeypatch.setattr(cache, "redis_client", lambda: _FakeRedis())

    @contextmanager
    def session():
        yield object()
    monkeypatch.setattr(job, "SessionLocal", session)
    monkeypatch.setattr(job, "active_workspaces", lambda db: ["a", "b", "c"])
    monkeypatch.setattr(job, "process_workspace", lambda db, ws, now, budget: budget)   # uses everything it is given
    assert job.rollup_tick() == {"ran": True, "workspaces": 3, "days": 30, "failed": 0}


def test_worker_starts_the_rollup_loop():
    import inspect
    from app import worker
    assert "adoption_rollup_loop" in inspect.getsource(worker.main)


_TABLES = ("guard_adoption_daily", "guard_adoption_user_daily", "guard_adoption_rollup_state")


def test_rollup_tables_force_row_level_security_with_the_workspace_policy():
    from app.core.config import settings
    engine = create_engine(settings.sqlalchemy_database_url)
    try:
        with engine.connect() as conn:
            for table in _TABLES:
                flags = conn.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                                          "WHERE oid = to_regclass(:t)"), {"t": "public." + table}).one()
                policy = conn.execute(text("SELECT qual FROM pg_policies WHERE schemaname = 'public' "
                                           "AND tablename = :t"), {"t": table}).scalars().all()
                assert tuple(flags) == (True, True), table
                assert len(policy) == 1 and "app.current_workspace" in policy[0], table
    except Exception as exc:  # noqa: BLE001
        pytest.skip("PostgreSQL unavailable: " + type(exc).__name__)
    finally:
        engine.dispose()


def test_rls_hides_other_workspaces_rows_from_a_non_superuser_role():
    from app.core.config import settings
    a, b = uuid.uuid4(), uuid.uuid4()
    engine = create_engine(settings.sqlalchemy_database_url)
    try:
        conn = engine.connect()
    except Exception:  # noqa: BLE001
        pytest.skip("PostgreSQL unavailable")
    tx = conn.begin()
    try:
        conn.execute(text("CREATE ROLE adoption_rls_probe NOLOGIN"))
    except Exception:  # noqa: BLE001
        tx.rollback(); conn.close(); engine.dispose()
        pytest.skip("cannot create a probe role")
    try:
        for ws in (a, b):
            conn.execute(text("INSERT INTO workspaces (id, name, created_at, updated_at, is_approved, plan) "
                              "VALUES (:i, 'rls', now(), now(), true, 'free')"), {"i": str(ws)})
            conn.execute(text("INSERT INTO guard_adoption_daily (workspace_id, day, actor, ai_tool, source) "
                              "VALUES (:i, current_date, 'x', 't', 'hook')"), {"i": str(ws)})
        conn.execute(text("GRANT SELECT ON guard_adoption_daily TO adoption_rls_probe"))
        conn.execute(text("SET LOCAL ROLE adoption_rls_probe"))
        conn.execute(text("SELECT set_config('app.current_workspace', :w, true)"), {"w": str(a)})
        seen = conn.execute(text("SELECT workspace_id FROM guard_adoption_daily WHERE actor = 'x'")).scalars().all()
        assert [str(w) for w in seen] == [str(a)]
        conn.execute(text("SELECT set_config('app.current_workspace', '', true)"))
        assert conn.execute(text("SELECT count(*) FROM guard_adoption_daily")).scalar() == 0
    finally:
        tx.rollback(); conn.close(); engine.dispose()
