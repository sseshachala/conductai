"""Streamed tool calls run the response policy gate (#2173) without crashing.

Regression: the check built ``PolicyContext(response_body=...)``, a field the
context does not have. Every streamed tool call raised TypeError, failed
closed, and came back to the client as "Tool response refused by Conduct."
"""
from __future__ import annotations

import asyncio

from app.guard.policy_types import PolicyAction, PolicyDecision
from app.modules.guard import gateway_v2_execute as gx

CALLS = [{"id": "toolu_1", "type": "function",
          "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}}]
BODY = {"model": "claude-opus-5-5", "max_tokens": 10,
        "messages": [{"role": "user", "content": "weather?"}],
        "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}]}


class _DB:
    def close(self):
        pass


def _check(monkeypatch, decision):
    seen = {}

    def fake_eval(ctx):
        seen["ctx"] = ctx
        return decision

    monkeypatch.setattr("app.core.database.SessionLocal", _DB)
    monkeypatch.setattr("app.core.workspace_context.set_workspace_rls", lambda db, ws: None)
    monkeypatch.setattr("app.guard.policy.evaluate_composed", fake_eval)
    check = gx._build_stream_tool_policy_check(
        workspace_id="ws-1", clerk_user_id=None, agent_identity_id=None, agent_risk_tier=None,
        ai_tool="claude-code", provider="anthropic", model="claude-opus-5-5", body=BODY,
        routing_meta={"tools_offered": ["get_weather"]},
    )
    return asyncio.run(check(CALLS)), seen


def test_allowed_tool_call_passes_and_gate_sees_the_reply(monkeypatch):
    result, seen = _check(monkeypatch, PolicyDecision(action=PolicyAction.ALLOW, source="test"))
    assert result == (True, None)
    ctx = seen["ctx"]
    assert ctx.gate == "response"
    assert ctx.tool_names_generated == ["get_weather"]
    assert ctx.body["choices"][0]["message"]["tool_calls"] == CALLS


def test_policy_block_still_blocks(monkeypatch):
    result, _ = _check(monkeypatch, PolicyDecision(action=PolicyAction.BLOCK, source="test", reason="nope"))
    assert result == (False, "nope")
