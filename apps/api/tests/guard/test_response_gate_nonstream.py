"""#1733 PR 4 — response gate (non-streaming path).

Verifies:
- Response-gate rule that fires BLOCK swaps the upstream body for a
  ConductGuard 451 envelope.
- Response-gate rule that fires WARN passes the original body through.
- ``flatten_response`` extracts text from Anthropic + OpenAI shapes.
- When the response gate itself errors, the workspace's deny_on_error
  setting decides (#2686): block by default, else pass through and record.
"""
from __future__ import annotations

import json
from unittest.mock import patch

from fastapi.responses import JSONResponse

from app.guard.policy import flatten_prompt, flatten_response
from app.guard.policy_types import PolicyAction, PolicyDecision
from app.modules.guard.routers.proxy import _apply_response_gate


def _resp(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(status_code=status, content=body)


def test_flatten_response_anthropic_shape():
    body = {"content": [{"type": "text", "text": "hello patient SSN 123-45-6789"}]}
    assert "SSN 123-45-6789" in flatten_response(body)


def test_flatten_response_openai_shape():
    body = {"choices": [{"message": {"content": "hello patient"}}]}
    assert flatten_response(body) == "hello patient"


def test_flatten_openai_responses_shapes():
    request = {
        "instructions": "follow policy",
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
    }
    response = {
        "output": [{"type": "message", "content": [{"type": "output_text", "text": "world"}]}],
    }
    assert flatten_prompt(request) == "follow policy\nhello"
    assert flatten_response(response) == "world"


def test_flatten_response_unknown_shape_returns_empty():
    assert flatten_response({"weird": True}) == ""


def test_flatten_prompt_still_ignores_response_shape():
    """Sanity: response-shape bodies must NOT flow through prompt extraction."""
    body = {"content": [{"type": "text", "text": "assistant reply"}]}
    assert flatten_prompt(body) == ""


def test_apply_response_gate_passes_through_on_allow():
    anthropic_response = _resp({"content": [{"type": "text", "text": "hi"}]})
    with patch(
        "app.guard.policy.evaluate_composed",
        return_value=PolicyDecision(action=PolicyAction.ALLOW, source="rule"),
    ):
        out = _apply_response_gate(
            anthropic_response, workspace_id="ws-a", provider="anthropic",
            model="claude-3", clerk_user_id="u1", agent_identity_id=None,
        )
    assert out is anthropic_response  # unchanged, same object


def test_apply_response_gate_replaces_body_on_block():
    anthropic_response = _resp({"content": [{"type": "text", "text": "SSN leak"}]})
    with patch(
        "app.guard.policy.evaluate_composed",
        return_value=PolicyDecision(
            action=PolicyAction.BLOCK, source="rule",
            reason="PHI detected in model reply", rule_id="hipaa-no-ssn-out",
        ),
    ):
        out = _apply_response_gate(
            anthropic_response, workspace_id="ws-a", provider="anthropic",
            model="claude-3", clerk_user_id="u1", agent_identity_id=None,
        )
    assert out is not anthropic_response
    assert out.status_code == 451
    payload = json.loads(out.body)
    assert payload["error"]["type"] == "conduct_guard_response_block"
    assert payload["error"]["rule_id"] == "hipaa-no-ssn-out"
    assert payload["error"]["gate"] == "response"


def _gate_with_engine_error(deny_on_error: bool):
    orig = _resp({"content": [{"type": "text", "text": "unchecked-reply-7f3a"}]})
    recorded = []
    with patch(
        "app.guard.policy.evaluate_composed",
        side_effect=RuntimeError("engine down"),
    ), patch(
        "app.modules.guard.response_gate_failure.workspace_denies_on_error",
        return_value=deny_on_error,
    ), patch(
        "app.modules.guard.observability.record_fail_open",
        side_effect=lambda *a, **k: recorded.append(k),
    ):
        out = _apply_response_gate(
            orig, workspace_id="ws-a", provider="anthropic",
            model="claude-3", clerk_user_id="u1", agent_identity_id=None,
        )
    return orig, out, recorded


def test_apply_response_gate_blocks_on_error_when_workspace_denies_on_error():
    """#2686: a response the gate could not check is not passed through by
    default; it follows the workspace's deny_on_error setting."""
    from app.modules.guard import fail_mode_constants as FM
    orig, out, recorded = _gate_with_engine_error(True)
    assert out is not orig
    assert out.status_code == FM.RESPONSE_GATE_ERROR_STATUS
    payload = json.loads(out.body)
    assert payload["error"]["type"] == FM.RESPONSE_GATE_ERROR_TYPE
    assert payload["error"]["gate"] == "response"
    assert "unchecked-reply-7f3a" not in out.body.decode()
    assert recorded == []


def test_apply_response_gate_passes_through_and_records_when_fail_open():
    """With deny_on_error off the response is unchanged and the fail-open is
    recorded so ops can see it."""
    from app.modules.guard import fail_mode_constants as FM
    orig, out, recorded = _gate_with_engine_error(False)
    assert out is orig
    assert recorded and recorded[0]["surface"] == FM.FAIL_OPEN_SURFACE_RESPONSE


def test_unknown_deny_on_error_setting_means_deny():
    from app.modules.guard.response_gate_failure import workspace_denies_on_error
    with patch("app.core.database.SessionLocal", side_effect=RuntimeError("db down")):
        assert workspace_denies_on_error("ws-a") is True


def test_apply_response_gate_context_labels_response_gate():
    """Regression: the ctx passed to evaluate_composed must have gate='response'."""
    orig = _resp({"content": [{"type": "text", "text": "hi"}]})
    seen = {}

    def _spy(ctx):
        seen["gate"] = ctx.gate
        return PolicyDecision(action=PolicyAction.ALLOW, source="rule")

    with patch("app.guard.policy.evaluate_composed", side_effect=_spy):
        _apply_response_gate(
            orig, workspace_id="ws-a", provider="anthropic",
            model="claude-3", clerk_user_id="u1", agent_identity_id=None,
        )
    assert seen["gate"] == "response"
