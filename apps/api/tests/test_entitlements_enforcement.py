"""DB-backed enforcement, endpoint and tenant-isolation tests (E01-S03, #2680)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest


def _db_ok() -> bool:
    try:
        import sqlalchemy
        from app.core.config import settings
        with sqlalchemy.create_engine(settings.sqlalchemy_database_url,
                                      connect_args={"connect_timeout": 3}).connect():
            return True
    except Exception:
        return False


if not _db_ok():
    pytest.skip("Postgres unreachable", allow_module_level=True)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.auth import check_permission, get_workspace_id  # noqa: E402
from app.core.database import SessionLocal, get_db  # noqa: E402
from app.modules.entitlements.router import router  # noqa: E402
from app.modules.guard import trial_upstream as tu  # noqa: E402
from app.modules.guard.trial_seed import TRIAL_IDENTITY_NAME, TRIAL_PLAN, seed_trial  # noqa: E402
from app.modules.guard.trial_teardown import teardown_trial  # noqa: E402


def _mk_ws(db, plan="free"):
    ws = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    db.execute(text("INSERT INTO workspaces (id, name, owner_id, plan, is_approved, created_at, updated_at) "
                    "VALUES (:id, :n, :o, :p, true, :now, :now)"),
               {"id": ws, "n": f"ent-{ws[:8]}", "o": f"u-{ws[:8]}", "p": plan, "now": now})
    db.commit()
    return ws


@pytest.fixture()
def db():
    s = SessionLocal()
    made: list[str] = []
    s.mk = lambda plan="free": made.append(_mk_ws(s, plan)) or made[-1]  # type: ignore[attr-defined]
    try:
        yield s
    finally:
        s.rollback()
        for ws in made:
            s.execute(text("DELETE FROM integrations WHERE workspace_id = :i"), {"i": ws})
            s.execute(text("DELETE FROM workspaces WHERE id = :i"), {"i": ws})
        s.commit()
        s.close()


def _client(db, ws):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_workspace_id] = lambda: ws
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_endpoint_returns_own_workspace_plan_only(db):
    free_ws, trial_ws = db.mk("free"), db.mk(TRIAL_PLAN)
    a = _client(db, free_ws).get("/entitlements/current").json()
    b = _client(db, trial_ws).get("/entitlements/current").json()
    assert a["workspace_id"] == free_ws and a["plan"] == "free" and a["limits"] == {}
    assert b["workspace_id"] == trial_ws and b["plan"] == TRIAL_PLAN and b["limits"]["trial.days"] == 14
    assert "trial.funded_upstream" not in a["features"]
    assert a["matrix_version"] == "1"
    # nothing secret-shaped in the response
    assert "token" not in str(a).lower()


def test_endpoint_has_view_permission_and_denies_non_members(db):
    ws = db.mk()
    route = next(r for r in router.routes if r.path == "/entitlements/current")
    perms = {getattr(d.call, "__conduct_permission__", None) for d in route.dependant.dependencies}
    assert "platform.workflows.view" in perms
    with pytest.raises(HTTPException) as exc:
        check_permission(user_id="stranger", workspace_id=ws, credentials=None, db=db,
                         permission="platform.workflows.view")
    assert exc.value.status_code == 403


def _trial_identity(db, ws):
    return db.execute(text("SELECT id FROM agent_identities WHERE workspace_id=:w AND name=:n"),
                      {"w": ws, "n": TRIAL_IDENTITY_NAME}).scalar()


def test_funded_upstream_enforced_by_plan_entitlement(db, monkeypatch):
    monkeypatch.setenv("GUARD_TRIAL_ANTHROPIC_KEY", "sk-test-not-real")
    monkeypatch.setattr(tu, "try_reserve_trial_slot", lambda *a, **k: True)
    monkeypatch.setattr("app.modules.guard.observability.trial_spend_alert.check_and_alert_trial_spend",
                        lambda *_: None)
    ws = db.mk("free")
    seed_trial(db, ws)
    db.commit()
    aid = str(_trial_identity(db, ws))
    key, status = tu.resolve_trial_key(db, ws, "anthropic", aid)
    assert status == "active" and key
    # Plan without the trial-credit entitlement is ineligible even with a live trial identity.
    db.execute(text("UPDATE workspaces SET plan='free' WHERE id=:w"), {"w": ws})
    db.commit()
    assert tu.resolve_trial_key(db, ws, "anthropic", aid) == (None, "ineligible")


def test_daily_cap_enforced_via_matrix_limit(db, monkeypatch):
    monkeypatch.setenv("GUARD_TRIAL_ANTHROPIC_KEY", "sk-test-not-real")
    monkeypatch.setattr(tu, "try_reserve_trial_slot", lambda *a, **k: True)
    ws = db.mk("free")
    seed_trial(db, ws)
    db.commit()
    aid = str(_trial_identity(db, ws))
    monkeypatch.setattr(tu, "get_trial_cap_used", lambda *a, **k: tu.TRIAL_DAILY_CAP)
    assert tu.resolve_trial_key(db, ws, "anthropic", aid) == (None, "exceeded")
    monkeypatch.setattr(tu, "get_trial_cap_used", lambda *a, **k: tu.TRIAL_DAILY_CAP - 1)
    monkeypatch.setattr("app.modules.guard.observability.trial_spend_alert.check_and_alert_trial_spend",
                        lambda *_: None)
    assert tu.resolve_trial_key(db, ws, "anthropic", aid)[1] == "active"


def test_teardown_downgrade_preserves_enforcement_and_evidence(db):
    ws = db.mk("free")
    seed_trial(db, ws)
    db.execute(text("INSERT INTO guard_audit_events (workspace_id, ai_tool, decision) "
                    "VALUES (:w, 'test', 'allow')"), {"w": ws})
    db.commit()
    before = db.execute(text("SELECT COUNT(*) FROM guard_audit_events WHERE workspace_id=:w"), {"w": ws}).scalar()
    assert teardown_trial(db, ws) is True
    db.commit()
    assert db.execute(text("SELECT plan FROM workspaces WHERE id=:w"), {"w": ws}).scalar() == "free"
    after = db.execute(text("SELECT COUNT(*) FROM guard_audit_events WHERE workspace_id=:w"), {"w": ws}).scalar()
    assert before == 1 and after == before  # audit evidence never deleted by a plan transition
    from app.modules.entitlements.service import has_feature
    from app.modules.entitlements import constants as c
    assert all(has_feature("free", f) for f in c.PROTECTED_FEATURES)
    assert teardown_trial(db, ws) is False  # idempotent replay
