"""Discarding the unpublished policy draft on PostgreSQL (#2687).

Real sessions: discard puts packs, custom rules and overrides back to the
published snapshot, leaves enforcement alone, refuses a draft the caller did
not see, refuses when there is nothing to discard, and writes an audit row.
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.models.workspace import Workspace
from app.modules.guard import policy_draft_discard as discard
from app.modules.guard import policy_publish_constants as C
from app.modules.guard import policy_sync_state as sync_state
from app.modules.guard import policy_versions as versions
from app.modules.guard.models import (
    GuardAuditEvent, GuardRuleOverride, WorkspaceCustomRule, WorkspaceSkillPack, get_policy_hash,
)
from app.modules.guard.policy_engine import compute_policy, invalidate_policy_cache

ADMIN = versions.Actor(user_id="discard-admin", email="admin@example.com")
PATTERN = "drop database"


@pytest.fixture
def factory():
    url = os.environ.get("DATABASE_URL", "")
    if not url or "test" not in (make_url(url).database or ""):
        pytest.skip("Requires a dedicated test database")
    engine = create_engine(url, connect_args={"connect_timeout": 2})
    try:
        engine.connect().close()
    except Exception:
        engine.dispose()
        pytest.skip("Test Postgres is not reachable")
    import app.main  # noqa: F401 — register every ORM relationship
    made = sessionmaker(bind=engine, expire_on_commit=False)
    created: list[uuid.UUID] = []

    def workspace() -> uuid.UUID:
        with made() as db:
            ws = Workspace(name="policy-discard-test", owner_id="discard-owner")
            db.add(ws)
            db.commit()
            created.append(ws.id)
            return ws.id

    made.workspace = workspace
    yield made
    with engine.begin() as conn:
        for ws in created:
            conn.execute(text("DELETE FROM guard_audit_events WHERE workspace_id = :ws"), {"ws": ws})
            conn.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws})
    engine.dispose()


def _rule(db, ws, rule_id, action="block"):
    db.add(WorkspaceCustomRule(workspace_id=ws, rule_id=rule_id, persona="agent", enabled=True,
                               body={"id": rule_id, "match_tool": "bash", "match_pattern": PATTERN,
                                     "action": action, "message": "no"}))
    db.commit()
    invalidate_policy_cache(db, ws)
    db.commit()


def _publish(db, ws):
    s = sync_state.publish_state(db, ws)
    return versions.publish(db, ws, actor=ADMIN, base_version=s["base_version"], draft_hash=s["draft_hash"])


def _discard(db, ws, **over):
    s = sync_state.publish_state(db, ws)
    args = {"base_version": s["base_version"], "draft_hash": s["draft_hash"], **over}
    return discard.discard_draft(db, ws, actor=ADMIN, **args)


def _any_pack(db) -> str | None:
    row = db.execute(text("SELECT slug FROM skill_packs WHERE slug <> 'conduct-base' ORDER BY slug LIMIT 1")).first()
    return row.slug if row else None


def test_discard_restores_rules_packs_and_overrides_without_touching_enforcement(factory):
    ws = factory.workspace()
    with factory() as db:
        _rule(db, ws, "keep")
        _rule(db, ws, "edit-me")
        v1 = _publish(db, ws)
        live_hash = get_policy_hash(db, ws, "agent")

        _rule(db, ws, "draft-new")                                            # added
        db.query(WorkspaceCustomRule).filter_by(workspace_id=ws, rule_id="keep").update({"enabled": False})
        row = db.query(WorkspaceCustomRule).filter_by(workspace_id=ws, rule_id="edit-me").one()
        row.body = {**row.body, "action": "warn"}                             # changed
        db.add(GuardRuleOverride(workspace_id=ws, rule_id="keep", disabled=True, reason="draft"))
        pack = _any_pack(db)
        if pack:
            db.add(WorkspaceSkillPack(workspace_id=ws, pack_slug=pack, installed_by="x"))
        db.commit()
        assert sync_state.publish_state(db, ws)["draft_has_changes"]

        result = _discard(db, ws)
        assert result.matches_published and result.remaining_changes == 0
        assert result.discarded["added"] >= 1 and result.discarded["changed"] >= 1
        state = sync_state.publish_state(db, ws)
        assert not state["draft_has_changes"] and state["draft_hash"] == v1.content_hash
        assert get_policy_hash(db, ws, "agent") == live_hash                 # enforcement unchanged
        assert {r["id"] for r in compute_policy(db, ws, "agent")} >= {"keep", "edit-me"}
        draft_new = db.query(WorkspaceCustomRule).filter_by(workspace_id=ws, rule_id="draft-new").one()
        assert draft_new.enabled is False                                     # kept, not deleted
        assert db.query(GuardRuleOverride).filter_by(workspace_id=ws).count() == 0
        if pack:
            assert db.query(WorkspaceSkillPack).filter_by(workspace_id=ws, pack_slug=pack).count() == 0
        audit = db.query(GuardAuditEvent).filter_by(workspace_id=ws, tool_call=C.AUDIT_DRAFT_DISCARDED).one()
        assert audit.user_email == "admin@example.com" and "restored_to_version=1" in audit.input_summary


def test_discard_refuses_a_draft_the_caller_did_not_see(factory):
    ws = factory.workspace()
    with factory() as db:
        _publish(db, ws)
        _rule(db, ws, "seen")
        seen = sync_state.publish_state(db, ws)["draft_hash"]
        _rule(db, ws, "unseen")
        with pytest.raises(versions.PublishConflict) as exc:
            _discard(db, ws, draft_hash=seen)
        assert exc.value.code == C.CONFLICT_DRAFT_CHANGED
        assert db.query(WorkspaceCustomRule).filter_by(workspace_id=ws, enabled=True).count() == 2


def test_discard_refuses_without_changes_or_without_a_version(factory):
    ws = factory.workspace()
    with factory() as db:
        with pytest.raises(versions.PublishConflict) as exc:
            _discard(db, ws)
        assert exc.value.code == C.CONFLICT_NO_VERSION
        _publish(db, ws)
        with pytest.raises(versions.PublishConflict) as exc:
            _discard(db, ws)
        assert exc.value.code == C.CONFLICT_NO_CHANGES
