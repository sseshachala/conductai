"""Configured / observed / verified per installation (#2696).

Pure view cases run everywhere; correlation and tenant-isolation cases use
PostgreSQL in a throwaway schema and skip when no database is reachable.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.guard.discovery_inventory import agent_view
from app.modules.guard.installation_protection import (
    latest_verifications,
    protection_view,
    verified_count,
    with_protection,
)
from app.modules.guard.verification import CANARY_RULE_ID

NOW = datetime.now(timezone.utc)
WS = uuid.uuid4()
OTHER_WS = uuid.uuid4()
INSTALL = "b" * 64
OTHER_INSTALL = "c" * 64
SESSION = "c0de5afe-1a2b-4c3d-9e4f-0123456789ab"


def _row(**overrides):
    values = {"id": uuid.uuid4(), "framework": "claude-code", "source": "inventory", "device_id": uuid.uuid4(),
              "installation_id": INSTALL, "detection": "installed", "evidence": {"hooks_configured": True},
              "last_seen_at": NOW, "first_seen_at": NOW, "hook_observed_at": None, "hook_event_id": None}
    return SimpleNamespace(**{**values, **overrides})


def _record(age=timedelta(0)):
    at = NOW - age
    return {"_at": at, "session": SESSION, "verified_at": at.isoformat(),
            "rule_id": CANARY_RULE_ID, "policy_hash": "hash16", "allow_event_id": "a1", "block_event_id": "b1",
            "allow_tool_use_id": "t1", "block_tool_use_id": "t2", "identity": {"kind": "user"}}


def test_configured_only_is_not_observed_or_verified():
    p = protection_view(agent_view(_row(), NOW), None, NOW)
    assert p["configured"]["state"] == "configured" and p["configured"]["hooks"] is True
    assert p["observed"]["state"] == "not_observed"
    assert p["verified"]["state"] == "not_verified"
    assert p["verified"]["next_command"] == "conduct guard tool verify --tool claude-code"
    assert p["verified"]["synthetic"] is True and p["verified"]["proves"] is None


def test_observed_is_separate_from_verified():
    p = protection_view(agent_view(_row(hook_observed_at=NOW, hook_event_id=uuid.uuid4()), NOW), None, NOW)
    assert p["observed"]["state"] == "observed"
    assert p["verified"]["state"] == "not_verified"


def test_verified_records_what_and_when():
    p = protection_view(agent_view(_row(), NOW), _record(), NOW)
    v = p["verified"]
    assert v["state"] == "verified" and v["next_command"] is None
    assert v["rule_id"] == CANARY_RULE_ID and v["policy_hash"] == "hash16"
    assert v["allow_event_id"] == "a1" and v["block_event_id"] == "b1"
    assert v["verified_at"] in v["proves"] and "not that every tool call" in v["proves"]
    assert "_at" not in v
    # Verification does not upgrade configuration or observation.
    assert p["observed"]["state"] == "not_observed"


def test_old_verification_is_stale_and_suggests_rerun():
    v = protection_view(agent_view(_row(), NOW), _record(timedelta(days=8)), NOW)["verified"]
    assert v["state"] == "stale" and v["next_command"]


def test_stale_scan_and_legacy_rows_do_not_claim_configuration():
    stale = agent_view(_row(last_seen_at=NOW - timedelta(days=3)), NOW)
    assert protection_view(stale, None, NOW)["configured"]["state"] == "stale"
    legacy = agent_view(_row(device_id=None, installation_id=None), NOW)
    assert protection_view(legacy, None, NOW)["configured"]["state"] == "unknown"


def test_unreadable_config_is_reported_not_guessed():
    view = agent_view(_row(evidence={"hooks_configured": True, "config_unreadable": True}), NOW)
    assert protection_view(view, None, NOW)["configured"]["state"] == "unreadable"


def test_non_canary_client_is_unsupported():
    v = protection_view(agent_view(_row(framework="langchain"), NOW), None, NOW)["verified"]
    assert v["state"] == "unsupported" and v["next_command"] is None


def test_tool_remediation_guides_review_setup_verify_and_removal():
    action = agent_view(_row(), NOW)["remediation"]
    assert action["command"] == "conduct guard tool setup --tool claude-code --dry-run"
    commands = [s["command"] for s in action["steps"]]
    assert commands[0].endswith("--dry-run")
    assert "conduct guard tool verify --tool claude-code" in commands
    assert commands[-1] == "conduct guard tool remove --tool claude-code --dry-run"


def test_list_route_attaches_protection():
    """The list and summary routes go through with_protection (no DB needed)."""
    import inspect

    from app.modules.guard.routers import discovery
    assert "with_protection" in inspect.getsource(discovery.list_agents)
    assert "verified_installations" in inspect.getsource(discovery.discovery_summary)


@pytest.fixture
def db():
    import app.main  # noqa: F401 — register every mapper
    from app.core.config import settings

    schema = "inst_prot_" + uuid.uuid4().hex
    admin = create_engine(settings.sqlalchemy_database_url)
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
    except Exception:  # noqa: BLE001 — any connection failure means skip
        pytest.skip("PostgreSQL unavailable")
    engine = create_engine(settings.sqlalchemy_database_url,
                           connect_args={"options": f"-csearch_path={schema},public"})
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE guard_audit_events (LIKE public.guard_audit_events INCLUDING DEFAULTS)"))
        session = sessionmaker(bind=engine)()
        yield session
        session.close()
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _event(db, *, decision, session=SESSION, install=INSTALL, ws=WS, rule=None,
           age=timedelta(0), agent_identity=None):
    from app.modules.guard.models import GuardAuditEvent
    row = GuardAuditEvent(
        id=uuid.uuid4(), workspace_id=ws, ai_tool="claude-code", source="hook", decision=decision,
        clerk_user_id="alice", agent_identity_id=agent_identity, hook_session_id=session, rule_id=rule,
        tool_use_id=f"{decision}-1", policy_hash="hash16", ts=NOW - age,
        routing_meta={"verification": {"installation_id": install}} if install else None,
    )
    db.add(row)
    db.commit()
    return row


def _pair(db, **kw):
    allowed = _event(db, decision="allowed", **kw)
    blocked = _event(db, decision="blocked", rule=CANARY_RULE_ID, **kw)
    return allowed, blocked


def test_pair_verifies_only_its_installation(db):
    allowed, blocked = _pair(db)
    out = latest_verifications(db, WS, [INSTALL, OTHER_INSTALL], NOW)
    assert set(out) == {INSTALL}
    assert out[INSTALL]["allow_event_id"] == str(allowed.id)
    assert out[INSTALL]["block_event_id"] == str(blocked.id)
    assert out[INSTALL]["identity"] == {"kind": "user"}


def test_block_alone_or_non_canary_rule_does_not_verify(db):
    _event(db, decision="blocked", rule=CANARY_RULE_ID)
    other = "c0de5afe-1a2b-4c3d-9e4f-0123456789ac"
    _event(db, decision="allowed", session=other)
    _event(db, decision="blocked", session=other, rule="no-env-read")
    assert latest_verifications(db, WS, [INSTALL], NOW) == {}


def test_ordinary_session_events_are_never_verification(db):
    _pair(db, session=str(uuid.uuid4()))
    assert latest_verifications(db, WS, [INSTALL], NOW) == {}


def test_other_workspace_canary_cannot_verify(db):
    _pair(db, ws=OTHER_WS)
    assert latest_verifications(db, WS, [INSTALL], NOW) == {}


def test_latest_pair_wins_and_lookback_applies(db):
    _pair(db, session="c0de5afe-1a2b-4c3d-9e4f-0123456789a1", age=timedelta(days=40))
    assert latest_verifications(db, WS, [INSTALL], NOW) == {}
    identity = uuid.uuid4()
    _pair(db, session="c0de5afe-1a2b-4c3d-9e4f-0123456789a2", age=timedelta(days=2), agent_identity=identity)
    out = latest_verifications(db, WS, [INSTALL], NOW)
    assert out[INSTALL]["session"].endswith("a2")
    assert out[INSTALL]["identity"] == {"kind": "agent_identity", "agent_identity_id": str(identity)}


def test_with_protection_attaches_states(db):
    _pair(db)
    agents = with_protection(db, WS, [agent_view(_row(), NOW)], NOW)
    assert agents[0]["protection"]["verified"]["state"] == "verified"
    assert verified_count(agents) == 1


def test_synthetic_clause_separates_canary_rows(db):
    from app.modules.guard.models import GuardAuditEvent
    from app.modules.guard.verification import synthetic_event_clause
    _pair(db)
    _event(db, decision="blocked", session=str(uuid.uuid4()), install=None, rule="no-env-read")
    synthetic = db.query(GuardAuditEvent).filter(synthetic_event_clause(GuardAuditEvent)).count()
    real = db.query(GuardAuditEvent).filter(~synthetic_event_clause(GuardAuditEvent)).count()
    assert (synthetic, real) == (2, 1)
