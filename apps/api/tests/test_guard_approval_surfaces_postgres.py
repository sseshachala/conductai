"""Hook and guard_check surfaces honor a bound approval exactly once (#2687).

Real PostgreSQL and the real approval service; only the policy evaluator
(the decision input) and identity resolution are fixed. Covers the requester
HTTP endpoints (CLI hooks) and MCP ``guard_check``: pending is an explicit
deny with an id and link, an identical retry after approval proceeds once,
and replay, changed arguments, another actor or tenant never proceed.
"""
from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.modules.guard.approval import apply_decision
from app.modules.guard.models import GuardApprovalRequest, GuardPolicyCache

RULE_ID = "surface-approval"


@pytest.fixture
def db_factory():
    url = os.environ.get("DATABASE_URL", "")
    if not url or "test" not in (make_url(url).database or ""):
        pytest.skip("Requires a dedicated test database")
    from app.core.database import SessionLocal
    try:
        with SessionLocal() as probe:
            probe.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("Test Postgres is not reachable")
    import app.main  # noqa: F401
    from app.models.workspace import Workspace
    created: list[uuid.UUID] = []

    def workspace() -> str:
        with SessionLocal() as db:
            ws = Workspace(name="approval-surface-test", owner_id="surface-owner")
            db.add(ws)
            db.flush()
            for persona in ("agent", "proxy"):
                db.add(GuardPolicyCache(workspace_id=ws.id, persona=persona, payload=[], version_hash="v1"))
            db.commit()
            created.append(ws.id)
            return str(ws.id)

    SessionLocal.workspace = workspace
    yield SessionLocal
    with SessionLocal() as db:
        for ws in created:
            db.execute(text("DELETE FROM guard_audit_events WHERE workspace_id = :ws"), {"ws": ws})
            db.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws})
        db.commit()


def _approve_latest(factory, ws: str) -> str:
    with factory() as db:
        row = (db.query(GuardApprovalRequest).filter(GuardApprovalRequest.workspace_id == uuid.UUID(ws))
               .order_by(GuardApprovalRequest.created_at.desc()).first())
        apply_decision(db, row, decision="approved", decider_email="approver@example.com",
                       decider_user_id="approver", reason=None)
        return str(row.id)


# ── Requester HTTP endpoints (CLI hooks) ─────────────────────────────────────

@pytest.fixture
def api(db_factory, monkeypatch):
    from app.core import auth
    from app.main import app
    from app.modules.guard.routers import approvals_requester

    identity = {"ws": None, "user": "hook-user"}
    monkeypatch.setattr(approvals_requester, "get_clerk_user_email", lambda _uid: None)
    app.dependency_overrides[auth.get_workspace_id] = lambda: identity["ws"]
    app.dependency_overrides[auth.get_user_id] = lambda: identity["user"]
    app.dependency_overrides[auth._bearer] = lambda: None
    try:
        yield TestClient(app), identity
    finally:
        for dep in (auth.get_workspace_id, auth.get_user_id, auth._bearer):
            app.dependency_overrides.pop(dep, None)


def _create(client, surface, tool_input=None):
    return client.post("/guard/approvals", json={
        "rule_id": RULE_ID, "rule_message": "needs approval", "tool_name": "bash",
        "tool_input": tool_input or {"command": "deploy prod"}, "surface": surface})


@pytest.mark.parametrize("surface,wait", [("claude-code", 240), ("codex-cli", 240), ("copilot-cli", 0),
                                          ("cursor", 0), ("windsurf", 0), ("lens", 0), ("mystery", 0)])
def test_wait_contract_per_surface(api, db_factory, surface, wait):
    client, identity = api
    identity["ws"] = db_factory.workspace()
    body = _create(client, surface).json()
    assert body["decision"] == "pending" and body["client_wait_sec"] == wait
    assert body["id"] and body["url"].endswith(body["id"]) and "retry" in body["message"]


def test_http_retry_after_approval_proceeds_once_and_redeem_is_bound(api, db_factory):
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    first = _create(client, "claude-code").json()
    assert _create(client, "claude-code").json()["id"] == first["id"]  # reused, approvers not re-notified
    redeem = f"/guard/approvals/{first['id']}/redeem"
    payload = {"tool_name": "bash", "tool_input": {"command": "deploy prod"}, "surface": "claude-code"}
    assert client.post(redeem, json=payload).json()["decision"] == "pending"
    _approve_latest(db_factory, ws)
    changed = client.post(redeem, json={**payload, "tool_input": {"command": "deploy prod --all"}}).json()
    assert changed["decision"] == "denied"
    identity["user"] = "other-user"
    assert client.post(redeem, json=payload).status_code == 404  # other actor cannot see it
    identity["user"], identity["ws"] = "hook-user", db_factory.workspace()
    assert client.post(redeem, json=payload).status_code == 404  # other tenant cannot see it
    identity["ws"] = ws
    used = client.post(redeem, json=payload).json()
    assert used["decision"] == "proceed" and used["consumed"] is True
    replay = client.post(redeem, json=payload).json()
    assert replay["decision"] == "denied" and "already used" in replay["reason"]
    assert _create(client, "claude-code").json()["decision"] == "pending"  # a new request is needed


def test_revoke_endpoint_blocks_use(api, db_factory):
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    first = _create(client, "cursor").json()
    _approve_latest(db_factory, ws)
    revoked = client.post(f"/guard/approvals/{first['id']}/revoke", json={"reason": "wrong change"})
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert _create(client, "cursor").json()["decision"] == "denied"
    again = client.post(f"/guard/approvals/{first['id']}/revoke", json={"reason": "again"})
    assert again.status_code == 409


# ── MCP guard_check ──────────────────────────────────────────────────────────

def _guard_check(db_factory, monkeypatch, ws, *, user="mcp-user", tool_input=None, session=None):
    from app.modules.guard import mcp_impls
    rule = {"rule_id": RULE_ID, "id": RULE_ID, "action": "approval", "message": "needs approval"}
    monkeypatch.setattr(mcp_impls, "_get_rules", lambda *a, **k: [rule])
    monkeypatch.setattr(mcp_impls, "_match_policy", lambda *a, **k: rule)
    with db_factory() as db:
        ctx = mcp_impls.GuardCtx(db=db, ws_uuid=uuid.UUID(ws), workspace_id=ws, resolved_token="",
                                 clerk_user_id=user, user_email=None, ai_tool="claude-code",
                                 session_id=session or str(uuid.uuid4()))
        return mcp_impls.guard_check_impl(ctx, tool_name="bash", tool_input=tool_input or {"command": "x"})


def test_guard_check_binds_and_consumes_once(db_factory, monkeypatch):
    ws = db_factory.workspace()
    pending = _guard_check(db_factory, monkeypatch, ws)
    assert pending.startswith("PENDING approval") and "request:" in pending and "decide:" in pending
    _approve_latest(db_factory, ws)
    # Same session + rule but a different payload, or another actor: never honored.
    assert _guard_check(db_factory, monkeypatch, ws, tool_input={"command": "y"}).startswith("PENDING approval")
    assert _guard_check(db_factory, monkeypatch, ws, user="other").startswith("PENDING approval")
    assert _guard_check(db_factory, monkeypatch, db_factory.workspace()).startswith("PENDING approval")
    # A new MCP session id for the identical call by the same actor is fine — once.
    assert _guard_check(db_factory, monkeypatch, ws) == "ok"
    assert _guard_check(db_factory, monkeypatch, ws).startswith("PENDING approval")
