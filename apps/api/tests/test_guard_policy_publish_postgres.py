"""Reviewed Guard policy versions on PostgreSQL (#2687 slice 3).

Real sessions against the migrated test database (no mocks): direct vs
reviewed mode, the evaluator enforcing only the published version, publish /
rollback, stale-base / changed-draft / no-change conflicts, concurrent
publish, version bump invalidating slice-1 approvals, audit rows, secret
redaction, cross-tenant isolation, RBAC, machine-token refusal and hook
client sync state.
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.auth import check_permission
from app.models.workspace import Workspace
from app.modules.guard import approval_binding as binding
from app.modules.guard import policy_publish_constants as C
from app.modules.guard import policy_sync_state as sync_state
from app.modules.guard import policy_versions as versions
from app.modules.guard.approval import apply_decision
from app.modules.guard.models import (
    GuardApprovalRequest, GuardAuditEvent, GuardPolicySyncState, GuardPolicyVersion,
    WorkspaceCustomRule, get_policy_hash,
)
from app.modules.guard.policy_engine import compute_policy, invalidate_policy_cache

ADMIN = versions.Actor(user_id="publisher-a", email="publisher@example.com")
FAKE_SECRET = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


@pytest.fixture
def factory():
    url = os.environ.get("DATABASE_URL", "")
    if not url or "test" not in (make_url(url).database or ""):
        pytest.skip("Requires a dedicated test database")
    engine = create_engine(url, connect_args={"connect_timeout": 2}, pool_size=12)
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
            ws = Workspace(name="policy-publish-test", owner_id="publish-owner")
            db.add(ws)
            db.commit()
            created.append(ws.id)
            return ws.id

    made.workspace = workspace
    yield made
    with engine.begin() as conn:
        for ws in created:
            conn.execute(text("DELETE FROM guard_audit_events WHERE workspace_id = :ws"), {"ws": ws})
            conn.execute(text("DELETE FROM workspace_users WHERE workspace_id = :ws"), {"ws": ws})
            conn.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws})
    engine.dispose()


def _add_rule(db, ws, rule_id, action="block", message="blocked by policy"):
    db.add(WorkspaceCustomRule(
        workspace_id=ws, rule_id=rule_id, persona="agent", enabled=True,
        body={"id": rule_id, "match_tool": "bash", "match_pattern": "rm -rf", "action": action,
              "message": message, "persona_affinity": ["agent", "gateway"]},
    ))
    db.commit()
    invalidate_policy_cache(db, ws)
    db.commit()


def _rule_ids(db, ws, persona="agent"):
    return {r["id"] for r in compute_policy(db, ws, persona)}


def _publish(db, ws, actor=ADMIN, note=None):
    state = sync_state.publish_state(db, ws)
    return versions.publish(db, ws, actor=actor, base_version=state["base_version"],
                            draft_hash=state["draft_hash"], note=note)


def test_direct_mode_applies_edits_until_first_publish(factory):
    ws = factory.workspace()
    with factory() as db:
        _add_rule(db, ws, "r-direct")
        assert "r-direct" in _rule_ids(db, ws)
        state = sync_state.publish_state(db, ws)
        assert state["mode"] == C.MODE_DIRECT and state["published"] is None
        assert state["base_version"] == 0 and not state["draft_has_changes"]


def test_evaluator_enforces_published_version_not_draft(factory):
    ws = factory.workspace()
    with factory() as db:
        _add_rule(db, ws, "r-one")
        v1 = _publish(db, ws)
        assert v1.version == 1 and v1.source == "publish" and v1.diff_summary["initial"]
        assert get_policy_hash(db, ws, "agent").startswith("v1-")

        _add_rule(db, ws, "r-two")  # saved draft edit
        assert _rule_ids(db, ws) == {"r-one"}
        assert "r-two" not in _rule_ids(db, ws, "gateway")
        state = sync_state.publish_state(db, ws)
        assert state["mode"] == C.MODE_REVIEWED and state["draft_has_changes"]
        diff = versions.diff_inputs(v1.snapshot, versions.draft_inputs(db, ws), include_values=True)
        assert [e["rule_id"] for e in diff["added"]] == ["r-two"] and diff["counts"]["added"] == 1

        v2 = _publish(db, ws)
        assert v2.version == 2 and v2.based_on_version == 1
        assert _rule_ids(db, ws) == {"r-one", "r-two"}
        assert v2.diff_summary["counts"] == {"added": 1, "removed": 0, "changed": 0}
        assert not sync_state.publish_state(db, ws)["draft_has_changes"]


def test_rollback_publishes_a_copy_and_keeps_the_draft(factory):
    ws = factory.workspace()
    with factory() as db:
        v1 = _publish(db, ws)
        _add_rule(db, ws, "r-new")
        _publish(db, ws)
        assert "r-new" in _rule_ids(db, ws)
        v3 = versions.rollback(db, ws, 1, actor=ADMIN, base_version=2, note="bad rule")
        assert v3.version == 3 and v3.source == "rollback" and v3.rolled_back_from == 1
        assert v3.content_hash == v1.content_hash
        assert "r-new" not in _rule_ids(db, ws)
        assert get_policy_hash(db, ws, "agent").startswith("v3-")
        assert sync_state.publish_state(db, ws)["draft_has_changes"]  # the saved rule is still a draft
        assert [r.version for r in versions.list_versions(db, ws, 10)] == [3, 2, 1]
        with pytest.raises(versions.PublishConflict) as same:
            versions.rollback(db, ws, 1, actor=ADMIN, base_version=3)
        assert same.value.code == C.CONFLICT_NO_CHANGES


def test_publish_conflicts_force_a_new_review(factory):
    ws = factory.workspace()
    with factory() as db:
        _publish(db, ws)
        with pytest.raises(versions.PublishConflict) as nothing:
            _publish(db, ws)
        assert nothing.value.code == C.CONFLICT_NO_CHANGES

        reviewed = sync_state.publish_state(db, ws)
        _add_rule(db, ws, "r-late")  # edited after the reviewer looked at the diff
        with pytest.raises(versions.PublishConflict) as changed:
            versions.publish(db, ws, actor=ADMIN, base_version=reviewed["base_version"],
                             draft_hash=reviewed["draft_hash"])
        assert changed.value.code == C.CONFLICT_DRAFT_CHANGED

        fresh = sync_state.publish_state(db, ws)
        with pytest.raises(versions.PublishConflict) as stale:
            versions.publish(db, ws, actor=ADMIN, base_version=0, draft_hash=fresh["draft_hash"])
        assert stale.value.code == C.CONFLICT_STALE_BASE and stale.value.current_version == 1
        assert db.query(GuardPolicyVersion).filter_by(workspace_id=ws).count() == 1


def test_concurrent_publish_only_one_wins(factory):
    ws = factory.workspace()
    with factory() as db:
        _add_rule(db, ws, "r-race")
        state = sync_state.publish_state(db, ws)
    results: list[str] = []
    barrier = threading.Barrier(6)

    def worker():
        with factory() as db:
            barrier.wait()
            try:
                versions.publish(db, ws, actor=ADMIN, base_version=state["base_version"],
                                 draft_hash=state["draft_hash"])
                results.append("won")
            except versions.PublishConflict as exc:
                results.append(exc.code)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("won") == 1
    assert set(results) - {"won"} <= {C.CONFLICT_STALE_BASE, C.CONFLICT_CONCURRENT}
    with factory() as db:
        assert db.query(GuardPolicyVersion).filter_by(workspace_id=ws).count() == 1


def test_publish_invalidates_approvals_bound_to_the_older_version(factory):
    ws = factory.workspace()
    rule = {"id": "r-approve", "message": "needs approval"}
    tool_input = {"command": "deploy prod"}

    def gate(db):
        return binding.gate(db, workspace_id=ws, actor="user:dev", surface="claude-code", rule=rule,
                            tool_name="bash", tool_input=tool_input, requester_user_id="dev",
                            notify=False)

    with factory() as db:
        _add_rule(db, ws, "r-approve", action="approval")
        _publish(db, ws)
        pending = gate(db)
        assert pending.verdict == "pending" and pending.row.policy_version.startswith("v1-")
        row = db.get(GuardApprovalRequest, pending.row.id)
        apply_decision(db, row, decision="approved", decider_email="approver@example.com",
                       decider_user_id="approver", reason=None)

        _add_rule(db, ws, "r-other")
        _publish(db, ws)  # version 2: the approval above is bound to version 1
        after = gate(db)
        assert not after.proceed and after.row.id != pending.row.id
        db.refresh(row)
        assert row.consumed_at is None


def test_publish_and_rollback_write_audit_rows(factory):
    ws = factory.workspace()
    with factory() as db:
        _publish(db, ws)
        _add_rule(db, ws, "r-audit")
        _publish(db, ws)
        versions.rollback(db, ws, 1, actor=ADMIN, base_version=2)
        rows = (
            db.query(GuardAuditEvent)
            .filter(GuardAuditEvent.workspace_id == ws, GuardAuditEvent.rule_id == C.AUDIT_RULE_ID)
            .order_by(GuardAuditEvent.ts.asc())
            .all()
        )
        assert [r.tool_call for r in rows] == [C.AUDIT_PUBLISHED, C.AUDIT_PUBLISHED, C.AUDIT_ROLLED_BACK]
        assert all(r.clerk_user_id == ADMIN.user_id and r.entry_hash for r in rows)
        assert "version=2" in rows[1].input_summary and "added=1" in rows[1].input_summary


def test_secrets_are_redacted_from_notes_and_diffs(factory):
    ws = factory.workspace()
    with factory() as db:
        _publish(db, ws)
        _add_rule(db, ws, "r-secret", message=f"token {FAKE_SECRET} must not leak")
        v1 = versions.latest_version(db, ws)
        live = versions.diff_inputs(v1.snapshot, versions.draft_inputs(db, ws), include_values=True)
        assert FAKE_SECRET not in repr(live)
        row = _publish(db, ws, note=f"rotated {FAKE_SECRET}")
        assert FAKE_SECRET not in (row.note or "") and "[REDACTED" in row.note
        assert FAKE_SECRET not in repr(row.diff_summary)
        audit = db.query(GuardAuditEvent).filter_by(workspace_id=ws, rule_id=C.AUDIT_RULE_ID).all()
        assert all(FAKE_SECRET not in (a.input_summary or "") for a in audit)


def test_versions_are_tenant_isolated(factory):
    ws, other = factory.workspace(), factory.workspace()
    with factory() as db:
        _add_rule(db, ws, "r-mine")
        _publish(db, ws)
        assert versions.latest_version(db, other) is None
        with pytest.raises(versions.VersionNotFound):
            versions.get_version(db, other, 1)
        with pytest.raises(versions.VersionNotFound):
            versions.rollback(db, other, 1, actor=ADMIN, base_version=1)
        assert "r-mine" not in _rule_ids(db, other)
        assert sync_state.publish_state(db, other)["mode"] == C.MODE_DIRECT


def test_publish_permission_is_seeded_for_admin_and_security_only(factory):
    ws = factory.workspace()
    with factory() as db:
        for uid, role in (("p-viewer", "viewer"), ("p-dev", "developer"), ("p-sec", "security"),
                          ("p-admin", "admin")):
            db.execute(text("INSERT INTO workspace_users (workspace_id, clerk_user_id, role, joined_at) "
                            "VALUES (:ws, :uid, :role, now())"), {"ws": ws, "uid": uid, "role": role})
        db.commit()

        def allowed(uid, permission):
            try:
                check_permission(user_id=uid, workspace_id=str(ws), credentials=None, db=db,
                                 permission=permission)
                return True
            except HTTPException as exc:
                assert exc.status_code == 403
                return False

        assert not allowed("p-viewer", C.PUBLISH_PERMISSION)
        assert not allowed("p-dev", C.PUBLISH_PERMISSION)
        assert allowed("p-sec", C.PUBLISH_PERMISSION)
        assert allowed("p-admin", C.PUBLISH_PERMISSION)
        assert allowed("p-dev", "guard.policies.view")  # can see effective vs draft state
        assert not allowed("outsider", C.PUBLISH_PERMISSION)


@pytest.mark.parametrize("token", ["cond_api_machine", "cond_agt_agent"])
def test_machine_credentials_cannot_publish(token):
    from app.modules.guard.routers.policies_versions import require_human_publisher
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    with pytest.raises(HTTPException) as exc:
        require_human_publisher(user_id="linked-user", credentials=creds)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        require_human_publisher(user_id=None, credentials=None)
    assert require_human_publisher(user_id="person", credentials=None) == "person"


@pytest.fixture
def api(factory, monkeypatch):
    from app.core import auth
    from app.main import app
    from app.modules.guard.routers import policies_versions

    identity = {"ws": None, "user": "publisher-http", "token": None}
    monkeypatch.setattr(policies_versions, "get_clerk_user_email", lambda _uid: "pub@example.com")
    app.dependency_overrides[auth.get_workspace_id] = lambda: identity["ws"]
    app.dependency_overrides[auth.get_user_id] = lambda: identity["user"]
    app.dependency_overrides[auth._bearer] = lambda: (
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=identity["token"]) if identity["token"] else None
    )
    try:
        yield TestClient(app), identity
    finally:
        for dep in (auth.get_workspace_id, auth.get_user_id, auth._bearer):
            app.dependency_overrides.pop(dep, None)


def test_http_publish_flow_conflicts_and_rollback(api, factory):
    client, identity = api
    ws = factory.workspace()
    identity["ws"] = str(ws)
    with factory() as db:
        _add_rule(db, ws, "r-http")

    state = client.get("/guard/policies/publish-state").json()
    assert state["mode"] == "direct" and state["base_version"] == 0
    first = client.post("/guard/policies/publish", json={
        "base_version": 0, "draft_hash": state["draft_hash"], "note": "baseline"})
    assert first.status_code == 201, first.text
    assert first.json()["version"]["version"] == 1
    assert first.json()["version"]["published_by_email"] == "pub@example.com"
    assert first.json()["effective_policy_hash"].startswith("v1-")

    with factory() as db:
        _add_rule(db, ws, "r-http-2")
    diff = client.get("/guard/policies/draft-diff").json()
    assert diff["has_changes"] and diff["base_version"] == 1
    assert [e["rule_id"] for e in diff["diff"]["added"]] == ["r-http-2"]

    stale = client.post("/guard/policies/publish", json={"base_version": 0, "draft_hash": diff["draft_hash"]})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == C.CONFLICT_STALE_BASE
    ok = client.post("/guard/policies/publish", json={"base_version": 1, "draft_hash": diff["draft_hash"]})
    assert ok.status_code == 201 and ok.json()["version"]["version"] == 2

    detail = client.get("/guard/policies/versions/2").json()
    assert {r["id"] for r in detail["rules"]["agent"]} == {"r-http", "r-http-2"}
    assert client.get("/guard/policies/versions/99").status_code == 404

    back = client.post("/guard/policies/versions/1/rollback", json={"base_version": 2})
    assert back.status_code == 201 and back.json()["version"]["rolled_back_from"] == 1
    listing = client.get("/guard/policies/versions").json()
    assert [v["version"] for v in listing] == [3, 2, 1]

    identity["token"] = "cond_api_machine-token"
    refused = client.post("/guard/policies/versions/2/rollback", json={"base_version": 3})
    assert refused.status_code == 403 and "signed-in person" in refused.json()["detail"]

    identity["token"] = None
    other = factory.workspace()
    identity["ws"] = str(other)
    assert client.get("/guard/policies/versions/1").status_code == 404
    assert client.post("/guard/policies/versions/1/rollback", json={"base_version": 1}).status_code == 404


def test_hook_sync_records_served_version_and_flags_stale_clients(factory, monkeypatch):
    from app.core import auth

    ws, other = factory.workspace(), factory.workspace()
    identities = {
        "cond_agt_laptop": type("AI", (), {"id": str(uuid.uuid4()), "workspace_id": ws, "name": "dev laptop"})(),
        "cond_agt_foreign": type("AI", (), {"id": str(uuid.uuid4()), "workspace_id": other, "name": "x"})(),
    }
    monkeypatch.setattr(auth, "_resolve_agent_token", lambda token, _db: (identities[token], None))
    with factory() as db:
        _publish(db, ws)
        compute_policy(db, ws, "agent")
        sync_state.record_hook_sync(db, ws, "cond_agt_laptop")
        sync_state.record_hook_sync(db, ws, "cond_agt_foreign")  # token from another workspace
        sync_state.record_hook_sync(db, ws, "eyJclerk.jwt")      # no stable client identity
        rows = db.query(GuardPolicySyncState).filter_by(workspace_id=ws).all()
        assert len(rows) == 1 and rows[0].policy_version == 1 and rows[0].label == "dev laptop"
        assert sync_state.publish_state(db, ws)["clients"][0]["status"] == "current"

        _add_rule(db, ws, "r-new")
        _publish(db, ws)
        state = sync_state.publish_state(db, ws)
        assert state["stale_clients"] == 1 and state["clients"][0]["status"] == "stale"
        sync_state.record_hook_sync(db, ws, "cond_agt_laptop")
        state = sync_state.publish_state(db, ws)
        assert state["stale_clients"] == 0 and state["clients"][0]["policy_version"] == 2


def test_clients_show_the_owner_email_for_auto_identities(factory):
    ws = factory.workspace()
    owner = f"user_{uuid.uuid4().hex[:12]}"
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    ident_id, nameless_id = str(uuid.uuid4()), str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.execute(text("INSERT INTO users (id, email, clerk_id, workspace_id, role, created_at) "
                        "VALUES (:id, :e, :c, :ws, 'developer', :now)"),
                   {"id": str(uuid.uuid4()), "e": email, "c": owner, "ws": ws, "now": now})
        for iid, own in ((ident_id, owner), (nameless_id, "user_nobody")):
            db.execute(text("INSERT INTO agent_identities (id, workspace_id, name, provider, token_prefix, "
                            "token_encrypted, created_at, owner_user_id) "
                            "VALUES (:id, :ws, :n, 'conduct', 'cond_agt_', 'x', :now, :o)"),
                       {"id": iid, "ws": ws, "n": f"{own} (auto)", "now": now, "o": own})
            db.add(GuardPolicySyncState(id=uuid.uuid4(), workspace_id=ws, client_key=f"agent:{iid}",
                                        client_kind="hook", label=f"{own} (auto)", agent_identity_id=iid,
                                        policy_version=None, policy_hash="", synced_at=now))
        db.commit()
        try:
            from app.core import auth_clerk
            looked_up = []
            def fake_provider(uid):
                looked_up.append(uid)
                return None
            orig = auth_clerk.get_clerk_user_email
            auth_clerk.get_clerk_user_email = fake_provider
            try:
                clients = {c["client_key"]: c for c in sync_state.publish_state(db, ws)["clients"]}
            finally:
                auth_clerk.get_clerk_user_email = orig
            assert clients[f"agent:{ident_id}"]["owner_email"] == email
            assert clients[f"agent:{nameless_id}"]["owner_email"] is None
            assert looked_up == ["user_nobody"]  # only unresolved owners reach the provider
        finally:
            db.execute(text("DELETE FROM guard_policy_sync_state WHERE workspace_id = :ws"), {"ws": ws})
            db.execute(text("DELETE FROM agent_identities WHERE workspace_id = :ws"), {"ws": ws})
            db.execute(text("DELETE FROM users WHERE workspace_id = :ws"), {"ws": ws})
            db.commit()


def test_auto_identity_without_owner_resolves_through_the_sign_in_provider(factory, monkeypatch):
    from app.core import auth_clerk
    ws = factory.workspace()
    owner = "user_" + uuid.uuid4().hex[:16]
    iid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    seen = []
    monkeypatch.setattr(auth_clerk, "get_clerk_user_email",
                        lambda uid: (seen.append(uid), "dev@example.com")[1] if uid == owner else None)
    with factory() as db:
        # Like production: no owner_user_id / created_by on the identity, only the auto name.
        db.execute(text("INSERT INTO agent_identities (id, workspace_id, name, provider, token_prefix, "
                        "token_encrypted, created_at) VALUES (:id, :ws, :n, 'conduct', 'cond_agt_', 'x', :now)"),
                   {"id": iid, "ws": ws, "n": f"{owner} (auto)", "now": now})
        db.add(GuardPolicySyncState(id=uuid.uuid4(), workspace_id=ws, client_key=f"agent:{iid}",
                                    client_kind="hook", label=f"{owner} (auto)", agent_identity_id=iid,
                                    policy_version=None, policy_hash="", synced_at=now))
        db.commit()
        try:
            client = sync_state.publish_state(db, ws)["clients"][0]
            assert client["owner_email"] == "dev@example.com" and seen == [owner]
        finally:
            db.execute(text("DELETE FROM guard_policy_sync_state WHERE workspace_id = :ws"), {"ws": ws})
            db.execute(text("DELETE FROM agent_identities WHERE workspace_id = :ws"), {"ws": ws})
            db.commit()
