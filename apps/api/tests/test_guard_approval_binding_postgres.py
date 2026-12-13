"""Bound, single-use Guard approvals on PostgreSQL (#2687).

Exercises ``approval_binding`` against the migrated test database with real
sessions (no mocks): bypass/replay, changed payload, actor/tenant/surface
mismatch, stale policy version, expiry, reject/revoke terminality, concurrent
consumption, secret redaction and the RBAC split between requester and
decider permissions.
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.auth import check_permission
from app.models.workspace import Workspace
from app.modules.guard import approval_binding as binding
from app.modules.guard.approval import apply_decision
from app.modules.guard.models import GuardApprovalRequest, GuardPolicyCache

RULE = {"id": "prod-deploy-approval", "message": "Prod deploy needs approval"}
INPUT = {"command": "kubectl apply -f prod.yaml"}
ACTOR = "user:requester-a"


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
            ws = Workspace(name="approval-binding-test", owner_id="binding-owner")
            db.add(ws)
            db.flush()
            db.add(GuardPolicyCache(workspace_id=ws.id, persona="agent", payload=[], version_hash="v1"))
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


def _gate(db, ws, *, actor=ACTOR, surface="claude-code", tool_input=None, rule=None):
    return binding.gate(db, workspace_id=ws, actor=actor, surface=surface, rule=rule or RULE,
                        tool_name="bash", tool_input=INPUT if tool_input is None else tool_input,
                        requester_user_id="requester-a", notify=False)


def _approve(db, row):
    row = db.get(GuardApprovalRequest, row.id)
    apply_decision(db, row, decision="approved", decider_email="approver@example.com",
                   decider_user_id="approver", reason=None)
    return row


def test_pending_is_reused_then_approval_is_consumed_exactly_once(factory):
    ws = factory.workspace()
    with factory() as db:
        first = _gate(db, ws)
        assert first.verdict == "pending" and first.created
        again = _gate(db, ws)
        assert again.verdict == "pending" and not again.created and again.row.id == first.row.id
        _approve(db, first.row)
        used = _gate(db, ws)
        assert used.proceed and used.row.id == first.row.id and used.row.consumed_at is not None
        replay = _gate(db, ws)
        assert replay.verdict == "pending" and replay.created and replay.row.id != first.row.id


@pytest.mark.parametrize("change", ["payload", "actor", "surface", "rule"])
def test_approval_is_not_honored_for_a_different_request(factory, change):
    ws = factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        _approve(db, original.row)
        kwargs = {
            "payload": {"tool_input": {"command": "kubectl apply -f prod.yaml --force"}},
            "actor": {"actor": "user:someone-else"},
            "surface": {"surface": "cursor"},
            "rule": {"rule": {"id": "other-rule", "message": "x"}},
        }[change]
        other = _gate(db, ws, **kwargs)
        assert not other.proceed and other.row.id != original.row.id
        db.refresh(original.row)
        assert original.row.consumed_at is None


def test_cross_tenant_approval_is_not_honored(factory):
    ws, other_ws = factory.workspace(), factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        _approve(db, original.row)
        foreign = _gate(db, other_ws)
        assert not foreign.proceed and foreign.row.workspace_id == other_ws
        redeemed = binding.redeem(db, foreign.row, actor=ACTOR, surface="claude-code",
                                  tool_name="bash", tool_input=INPUT)
        assert not redeemed.proceed
        db.refresh(original.row)
        assert original.row.consumed_at is None


def test_stale_policy_version_is_not_honored(factory):
    ws = factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        _approve(db, original.row)
        db.get(GuardPolicyCache, (ws, "agent")).version_hash = "v2"
        db.commit()
        stale = binding.redeem(db, original.row, actor=ACTOR, surface="claude-code",
                               tool_name="bash", tool_input=INPUT)
        assert stale.verdict == "denied" and "policy changed" in stale.reason
        fresh = _gate(db, ws)
        assert fresh.verdict == "pending" and fresh.row.policy_version == "v2"


def test_expired_approval_is_not_honored(factory):
    ws = factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        row = _approve(db, original.row)
        row.timeout_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        expired = binding.redeem(db, row, actor=ACTOR, surface="claude-code", tool_name="bash", tool_input=INPUT)
        assert expired.verdict == "denied" and "expired" in expired.reason
        assert _gate(db, ws).created


def test_reject_and_revoke_are_terminal(factory):
    ws = factory.workspace()
    with factory() as db:
        rejected = _gate(db, ws)
        apply_decision(db, db.get(GuardApprovalRequest, rejected.row.id), decision="rejected",
                       decider_email="a@example.com", decider_user_id="approver", reason="no")
        assert _gate(db, ws).verdict == "denied"
        with pytest.raises(ValueError):
            apply_decision(db, db.get(GuardApprovalRequest, rejected.row.id), decision="approved",
                           decider_email=None, decider_user_id=None, reason=None)

        other = _gate(db, ws, tool_input={"command": "kubectl delete ns prod"})
        approved = _approve(db, other.row)
        assert binding.revoke(db, approved, revoker_email="sec@example.com", revoker_user_id="sec",
                              reason="changed my mind")
        denied = _gate(db, ws, tool_input={"command": "kubectl delete ns prod"})
        assert denied.verdict == "denied" and "revoked" in denied.reason


def test_consumed_approval_cannot_be_revoked(factory):
    ws = factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        _approve(db, original.row)
        assert _gate(db, ws).proceed
        row = db.get(GuardApprovalRequest, original.row.id)
        assert not binding.revoke(db, row, revoker_email=None, revoker_user_id="sec", reason="late")
        assert row.status == "approved" and row.consumed_at is not None


def test_concurrent_consumers_only_one_wins(factory):
    ws = factory.workspace()
    with factory() as db:
        original = _gate(db, ws)
        _approve(db, original.row)
    workers = 8
    barrier = threading.Barrier(workers)
    results: list[bool] = []
    lock = threading.Lock()

    def consume() -> None:
        with factory() as db:
            row = db.get(GuardApprovalRequest, original.row.id)
            barrier.wait()
            won = binding.consume(db, row, actor=ACTOR, surface="claude-code",
                                  digest=binding.action_hash("bash", INPUT), version="v1")
            with lock:
                results.append(won)

    threads = [threading.Thread(target=consume) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False] * (workers - 1) + [True]


def test_concurrent_retries_through_gate_proceed_once(factory):
    ws = factory.workspace()
    with factory() as db:
        _approve(db, _gate(db, ws).row)
    workers = 6
    barrier = threading.Barrier(workers)
    verdicts: list[str] = []
    lock = threading.Lock()

    def retry() -> None:
        with factory() as db:
            barrier.wait()
            verdict = _gate(db, ws).verdict
            with lock:
                verdicts.append(verdict)

    threads = [threading.Thread(target=retry) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert verdicts.count("proceed") == 1


def test_secret_in_payload_is_redacted_but_still_bound(factory):
    ws = factory.workspace()
    secret = "sk-ant-api03-" + "A" * 80
    payload = {"command": f"curl -H 'x-api-key: {secret}' https://api.example.com"}
    with factory() as db:
        gate = _gate(db, ws, tool_input=payload)
        row = db.get(GuardApprovalRequest, gate.row.id)
        assert secret not in str(row.tool_input)
        assert secret not in binding.pending_message(row)
        assert secret not in (row.action_hash or "") and len(row.action_hash) == 64
        assert row.requester_actor == ACTOR and "cond_" not in row.requester_actor
        _approve(db, row)
        assert _gate(db, ws, tool_input=payload).proceed


def test_machine_token_actor_is_a_fingerprint():
    token = "cond_api_" + "x" * 40
    actor = binding.actor_key(None, token)
    assert actor.startswith("token:") and token not in actor
    assert binding.actor_key(None, None) is None


def test_unattributable_requester_is_denied(factory):
    ws = factory.workspace()
    with factory() as db:
        gate = binding.gate(db, workspace_id=ws, actor=None, surface="claude-code", rule=RULE,
                            tool_name="bash", tool_input=INPUT, notify=False)
        assert gate.verdict == "denied" and gate.row is None


def test_requester_and_decider_permissions(factory):
    ws = factory.workspace()
    with factory() as db:
        for uid, role in (("perm-viewer", "viewer"), ("perm-dev", "developer"), ("perm-sec", "security")):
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

        assert allowed("perm-viewer", "guard.policies.view")      # requester gate/redeem
        assert allowed("perm-dev", "guard.policies.view")
        assert not allowed("perm-dev", "platform.approvals.decide")  # cannot decide/revoke
        assert allowed("perm-sec", "platform.approvals.decide")
        assert not allowed("outsider", "guard.policies.view")      # non-member
