"""Conduct MCP server, Lens adapter and LLM gateway approvals (#2687).

Same contract as the hook surfaces (see test_guard_approval_surfaces_postgres):
real PostgreSQL and approval service, fixed policy decision. Pending is an
explicit deny carrying the request id and link; an identical retry after
approval runs the tool once; replay, changed arguments, another actor or
tenant, and storage failure never run it.
"""
from __future__ import annotations

import json
import time
import uuid

import pytest

from app.guard.policy_types import PolicyAction, PolicyDecision
from app.mcp import lens_adapter, server
from app.mcp.server import MCPContext
from app.modules.guard.models import GuardApprovalRequest
from app.tools.registry import ToolRegistry
from app.tools.types import ToolDef
from tests.test_guard_approval_surfaces_postgres import RULE_ID, _approve_latest, db_factory  # noqa: F401

ARGS = {"target": "prod"}


def _rows(factory, ws: str) -> int:
    with factory() as db:
        return db.query(GuardApprovalRequest).filter(GuardApprovalRequest.workspace_id == uuid.UUID(ws)).count()


# ── Conduct MCP server + Lens adapter ────────────────────────────────────────

@pytest.fixture
def tool_calls(monkeypatch):
    calls: list[dict] = []
    registry = ToolRegistry()
    registry.register(ToolDef(name="deploy", description="canary", input_schema={"type": "object"},
                              impl=lambda ctx, **kw: calls.append(kw) or {"ok": True}))
    decision = PolicyDecision(action=PolicyAction.APPROVAL, source="fixture", rule_id=RULE_ID,
                              reason="needs approval")
    monkeypatch.setattr(server, "evaluate_composed", lambda _ctx: decision)
    monkeypatch.setattr(lens_adapter, "evaluate_composed", lambda _ctx: decision)
    monkeypatch.setattr(lens_adapter, "default_registry", registry)
    return registry, calls


def _mcp(registry, ws, user="mcp-user", args=None):
    ctx = MCPContext(workspace_id=ws, clerk_user_id=user, surface="claude.ai")
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "deploy", "arguments": args or ARGS}}
    return server.dispatch(request, ctx, registry)["result"]


def test_mcp_server_pending_then_single_use(db_factory, tool_calls):
    registry, calls = tool_calls
    ws = db_factory.workspace()
    pending = _mcp(registry, ws)
    assert pending["isError"] and pending["_approvalPending"] and pending["_approvalId"]
    assert pending["_approvalUrl"].endswith(pending["_approvalId"]) and not calls
    assert _mcp(registry, ws)["_approvalId"] == pending["_approvalId"]  # no duplicate request
    _approve_latest(db_factory, ws)
    assert _mcp(registry, ws, args={"target": "staging"})["_approvalPending"]
    assert _mcp(registry, ws, user="intruder")["_approvalPending"]
    assert _mcp(registry, db_factory.workspace())["_approvalPending"]
    assert not calls
    assert "isError" not in _mcp(registry, ws) and calls == [ARGS]
    assert _mcp(registry, ws)["_approvalPending"] and calls == [ARGS]  # replay needs a new approval


def test_mcp_server_fails_closed_when_storage_is_down(tool_calls, monkeypatch):
    registry, calls = tool_calls
    import app.core.database as database

    def broken():
        raise RuntimeError("db down")
    monkeypatch.setattr(database, "SessionLocal", broken)
    result = _mcp(registry, str(uuid.uuid4()))
    assert result["isError"] and not result["_approvalPending"] and not calls
    assert "unavailable" in result["content"][0]["text"]


def test_lens_adapter_pending_then_single_use(db_factory, tool_calls):
    registry, calls = tool_calls
    ws = db_factory.workspace()
    ctx = MCPContext(workspace_id=ws, clerk_user_id="lens-user", surface="lens")
    pending = json.loads(lens_adapter.dispatch("deploy", json.dumps(ARGS), ctx))
    assert pending["approval_pending"] and pending["approval_request_id"] and "approval_url" in pending
    _approve_latest(db_factory, ws)
    other = MCPContext(workspace_id=ws, clerk_user_id="someone-else", surface="lens")
    assert json.loads(lens_adapter.dispatch("deploy", json.dumps(ARGS), other))["approval_pending"]
    assert json.loads(lens_adapter.dispatch("deploy", json.dumps(ARGS), ctx)) == {"ok": True}
    assert json.loads(lens_adapter.dispatch("deploy", json.dumps(ARGS), ctx))["approval_pending"]
    assert calls == [ARGS]


# ── LLM gateway ──────────────────────────────────────────────────────────────

class _Background:
    def add_task(self, *_a, **_k):
        pass


def _gateway(ws, body, user="gw-user"):
    from app.modules.guard.routers._proxy_helpers import render_approval
    decision = PolicyDecision(action=PolicyAction.APPROVAL, source="fixture", rule_id=RULE_ID,
                              reason="needs approval")
    return render_approval(decision, _Background(), ws, user, "claude-code", "anthropic", "model-x",
                           body, "summary", None, None, None, None, None, time.monotonic(),
                           lambda *a, **k: None, token=None)


def test_gateway_identical_retry_proceeds_once(db_factory):
    ws = db_factory.workspace()
    body = {"messages": [{"role": "user", "content": "rotate prod keys"}]}
    first = _gateway(ws, body)
    assert first.status_code == 428
    error = json.loads(first.body)["error"]
    assert error["approval_request_id"] and error["approval_url"] and error["expires_at"]
    _approve_latest(db_factory, ws)
    assert _gateway(ws, {"messages": [{"role": "user", "content": "rotate all keys"}]}).status_code == 428
    assert _gateway(ws, body, user="other").status_code == 428
    assert _gateway(ws, body) is None
    assert _gateway(ws, body).status_code == 428
    assert _rows(db_factory, ws) == 4
