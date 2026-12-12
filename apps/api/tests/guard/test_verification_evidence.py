"""Verification evidence endpoint (#2696): permission, own-scope and tenant isolation.

DB-backed cases run on PostgreSQL in a throwaway schema and are skipped when no
database is reachable; the contract cases below run everywhere.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.guard.verification import is_verification_session

WS = uuid.uuid4()
OTHER_WS = uuid.uuid4()
DEVICE = uuid.uuid4()
INSTALL = "b" * 64
SESSION = "c0de5afe-1a2b-4c3d-9e4f-0123456789ab"


def test_session_shape_is_reserved_and_strict():
    assert is_verification_session(SESSION)
    for value in (None, "", "hook-xyz", SESSION.upper(), SESSION + "0", str(uuid.uuid4()),
                  "c0de5afe-1a2b-1c3d-9e4f-0123456789ab"):
        assert not is_verification_session(value)


def _route():
    from app.modules.guard.routers.events_verification import router
    return next(r for r in router.routes if getattr(r, "path", "") == "/guard/events/verification")


def test_endpoint_requires_view_own_permission_and_identity():
    from app.core.auth import get_user_id, get_workspace_id
    deps = [d.call for d in _route().dependant.dependencies]
    # conftest tags each route's declared permission (see tests/conftest.py).
    assert "guard.activity.view_own" in {getattr(c, "__conduct_permission__", None) for c in deps}
    assert get_user_id in deps and get_workspace_id in deps


def test_machine_credential_without_user_is_forbidden():
    from app.modules.guard.routers.events_verification import verification_evidence
    with pytest.raises(HTTPException) as exc:
        verification_evidence(installation_id=INSTALL, device_id=DEVICE, session=SESSION,
                              workspace_id=str(WS), user_id=None, _permission="x", db=None)
    assert exc.value.status_code == 403


@pytest.fixture
def db():
    import app.main  # noqa: F401 — register every mapper
    from app.core.config import settings

    schema = "verify_ev_" + uuid.uuid4().hex
    admin = create_engine(settings.sqlalchemy_database_url)
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
    except Exception:
        pytest.skip("PostgreSQL unavailable")
    engine = create_engine(settings.sqlalchemy_database_url,
                           connect_args={"options": f"-csearch_path={schema},public"})
    try:
        with engine.begin() as conn:
            for table in ("guard_audit_events", "agent_identities", "discovered_agents"):
                conn.execute(text(f"CREATE TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS)"))
        session = sessionmaker(bind=engine)()
        yield session
        session.close()
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _event(db, *, user, decision, ws=WS, session=SESSION, install=INSTALL, rule=None):
    from app.modules.guard.models import GuardAuditEvent
    row = GuardAuditEvent(
        id=uuid.uuid4(), workspace_id=ws, ai_tool="claude-code", source="hook", decision=decision,
        clerk_user_id=user, hook_session_id=session, rule_id=rule, tool_use_id=f"{decision}-1",
        policy_hash="hash16", ts=datetime.now(timezone.utc),
        routing_meta={"verification": {"installation_id": install}},
    )
    db.add(row)
    db.commit()
    return row


def _installation(db, ws=WS, observed_event=None):
    from app.modules.guard.models import DiscoveredAgent
    now = datetime.now(timezone.utc)
    db.add(DiscoveredAgent(id=uuid.uuid4(), workspace_id=ws, framework="claude-code", source="inventory",
                           device_id=DEVICE, installation_id=INSTALL, under_guard=False, proxy_routed=False,
                           hook_observed_at=now if observed_event else None, hook_event_id=observed_event,
                           first_seen_at=now, last_seen_at=now))
    db.commit()


def _call(db, user, ws=WS, session=SESSION):
    from app.modules.guard.routers.events_verification import verification_evidence
    return verification_evidence(installation_id=INSTALL, device_id=DEVICE, session=session,
                                 workspace_id=str(ws), user_id=user, _permission="x", db=db)


def test_owner_sees_correlated_canary_decisions(db):
    _event(db, user="alice", decision="allowed")
    _event(db, user="alice", decision="blocked", rule="no-env-read")
    _event(db, user="alice", decision="allowed", install="c" * 64)  # other installation
    out = _call(db, "alice")
    events = out["verification"]["events"]
    assert [e["decision"] for e in events] == ["allowed", "blocked", "allowed"]
    assert [e["installation_matched"] for e in events] == [True, True, False]
    assert events[1]["rule_id"] == "no-env-read" and events[1]["policy_hash"] == "hash16"
    assert out["installation"] is None


def test_other_member_cannot_read_someone_elses_canary(db):
    _event(db, user="alice", decision="blocked", rule="no-env-read")
    assert _call(db, "bob")["verification"]["events"] == []


def test_other_workspace_events_and_installations_are_isolated(db):
    _event(db, user="alice", decision="blocked", ws=OTHER_WS)
    _installation(db, ws=OTHER_WS, observed_event=uuid.uuid4())
    out = _call(db, "alice")
    assert out["verification"]["events"] == [] and out["installation"] is None


def test_observed_installation_activity_is_reported_separately(db):
    event_id = uuid.uuid4()
    _installation(db, observed_event=event_id)
    out = _call(db, "alice", session=None)
    assert out["verification"] is None
    assert out["installation"]["hook_event_id"] == str(event_id)
    assert out["installation"]["hook_observed_at"]
