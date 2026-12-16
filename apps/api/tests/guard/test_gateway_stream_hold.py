"""Streamed replies are held and checked where a response rule can block (#2686).

Before #2686 the end-of-stream scan only logged: the client had already
received the text. Workspaces with blocking response rules now get the reply
held, checked, then released or replaced with one protocol error frame.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

from fastapi.responses import JSONResponse, StreamingResponse

from app.guard.policy_types import PolicyAction, PolicyDecision
from app.modules.guard import fail_mode_constants as FM
from app.modules.guard import gateway_stream_constants as SC
from app.modules.guard import gateway_stream_hold as hold
from app.modules.guard.gateway_helpers import _apply_response_gate, _wrap_streaming_response

ANTHROPIC = (
    b'event: content_block_delta\n'
    b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"secret-7f3a"}}\n\n'
    b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
)
CHAT = b'data: {"choices":[{"delta":{"content":"secret-7f3a"}}]}\n\ndata: [DONE]\n\n'


async def _upstream(*chunks, delay=0.0):
    for chunk in chunks:
        if delay:
            await asyncio.sleep(delay)
        yield chunk


def _drain(response: StreamingResponse) -> list[bytes]:
    async def run():
        return [c if isinstance(c, bytes) else c.encode() async for c in response.body_iterator]
    return asyncio.run(run())


def _wrap(body: bytes, decision=None, *, error=None, operation=SC.OPERATION_ANTHROPIC_MESSAGES, deny=True):
    inner = StreamingResponse(_upstream(body[:40], body[40:]), media_type="text/event-stream")
    side = {"side_effect": error} if error else {"return_value": decision}
    with patch("app.guard.policy.evaluate_composed", **side), \
         patch("app.modules.guard.response_gate_failure.workspace_denies_on_error", return_value=deny), \
         patch("app.modules.guard.observability.record_fail_open"):
        wrapped = _wrap_streaming_response(
            inner, workspace_id="ws-a", provider="anthropic", model="m",
            clerk_user_id="u1", agent_identity_id=None, hold=True, operation=operation,
        )
        return _drain(wrapped)


def _block(rule="no-secret"):
    return PolicyDecision(action=PolicyAction.BLOCK, source="rule", reason="no secrets", rule_id=rule)


def _error_event(chunks: list[bytes]) -> dict:
    body = b"".join(chunks).decode()
    assert "secret-7f3a" not in body
    line = next(ln for ln in body.splitlines() if ln.startswith("data: {"))
    payload = json.loads(line[6:])
    return payload["error"]


def test_blocked_anthropic_stream_is_replaced_with_one_error_event():
    err = _error_event(_wrap(ANTHROPIC, _block()))
    assert err["type"] == SC.STREAM_HOLD_BLOCK_ERROR_TYPE
    assert err["message"] == "no secrets" and err["gate"] == "response"


def test_blocked_chat_stream_ends_with_done():
    chunks = _wrap(CHAT, _block(), operation=SC.OPERATION_OPENAI_CHAT)
    assert _error_event(chunks)["type"] == SC.STREAM_HOLD_BLOCK_ERROR_TYPE
    assert b"".join(chunks).endswith(b"data: [DONE]\n\n")


def test_approval_verdict_withholds_the_stream():
    decision = PolicyDecision(action=PolicyAction.APPROVAL, source="rule", reason="ask", rule_id="r")
    assert _error_event(_wrap(ANTHROPIC, decision))["message"] == FM.RESPONSE_APPROVAL_WITHHELD_MESSAGE


def test_allowed_stream_is_released_byte_for_byte():
    allow = PolicyDecision(action=PolicyAction.ALLOW, source="rule")
    assert b"".join(_wrap(ANTHROPIC, allow)) == ANTHROPIC


def test_check_error_withholds_when_workspace_denies_on_error():
    err = _error_event(_wrap(ANTHROPIC, error=RuntimeError("engine down")))
    assert err["type"] == FM.RESPONSE_GATE_ERROR_TYPE


def test_check_error_releases_when_deny_on_error_is_off():
    assert b"".join(_wrap(ANTHROPIC, error=RuntimeError("engine down"), deny=False)) == ANTHROPIC


def test_held_stream_sends_keepalives_while_upstream_is_slow():
    async def run():
        async def check(_body):
            return None
        out = []
        async for chunk in hold.hold_and_gate(
            _upstream(ANTHROPIC[:40], ANTHROPIC[40:], delay=0.05),
            operation=SC.OPERATION_ANTHROPIC_MESSAGES, check=check, keepalive_seconds=0.02,
        ):
            out.append(chunk)
        return out
    out = asyncio.run(run())
    assert SC.ANTHROPIC_PING_FRAME in out
    assert out[-1] == ANTHROPIC


def test_keepalives_continue_when_upstream_sends_its_own_pings():
    """A held upstream that pings constantly must not starve the client."""
    async def run():
        async def check(_body):
            return None
        pings = [SC.ANTHROPIC_PING_FRAME] * 6
        out = []
        async for chunk in hold.hold_and_gate(
            _upstream(*pings, delay=0.01), operation=SC.OPERATION_ANTHROPIC_MESSAGES,
            check=check, keepalive_seconds=0.025,
        ):
            out.append(chunk)
        return out
    out = asyncio.run(run())
    assert out.count(SC.ANTHROPIC_PING_FRAME) >= 1 and len(out) >= 2


def test_oversized_held_stream_is_withheld(monkeypatch):
    monkeypatch.setattr(SC, "STREAM_HOLD_MAX_BYTES", 10)
    async def run():
        async def check(_body):
            raise AssertionError("not reached")
        return [c async for c in hold.hold_and_gate(
            _upstream(ANTHROPIC), operation=SC.OPERATION_ANTHROPIC_MESSAGES, check=check)]
    out = asyncio.run(run())
    assert _error_event(out)["message"] == SC.STREAM_HOLD_TOO_LARGE_MESSAGE


def test_unheld_stream_still_streams_and_only_logs():
    inner = StreamingResponse(_upstream(ANTHROPIC), media_type="text/event-stream")
    with patch("app.guard.policy.evaluate_composed", return_value=_block()):
        wrapped = _wrap_streaming_response(
            inner, workspace_id="ws-a", provider="anthropic", model="m",
            clerk_user_id="u1", agent_identity_id=None,
        )
        assert b"".join(_drain(wrapped)) == ANTHROPIC


# ── which workspaces are held ────────────────────────────────────────

def _holds(rules, *, advisory=False, error=None):
    class _Cfg:
        advisory_mode = advisory

    class _Query:
        def filter(self, *a):
            return self

        def first(self):
            return _Cfg()

    class _Db:
        def query(self, *_):
            return _Query()

        def close(self):
            pass

    compute = {"side_effect": error} if error else {"return_value": rules}
    with patch("app.core.database.SessionLocal", return_value=_Db()), \
         patch("app.core.workspace_context.set_workspace_rls"), \
         patch("app.modules.guard.policy_engine.canonical_workspace_id",
               return_value="00000000-0000-0000-0000-000000000001"), \
         patch("app.modules.guard.policy_engine.compute_policy", **compute):
        return hold.workspace_holds_streamed_replies("ws-a")


RESPONSE_BLOCK = {"rule_id": "r", "match_prompt": "secret", "gates": ["response"], "action": "block"}


def test_workspace_with_blocking_response_rule_is_held():
    assert _holds([RESPONSE_BLOCK]) is True


def test_prompt_only_or_warn_rules_are_not_held():
    assert _holds([{**RESPONSE_BLOCK, "gates": ["prompt"]}, {**RESPONSE_BLOCK, "action": "warn"}]) is False


def test_advisory_workspace_is_not_held():
    assert _holds([RESPONSE_BLOCK], advisory=True) is False


def test_unknown_rules_mean_hold():
    assert _holds(None, error=RuntimeError("db down")) is True


# ── non-streaming approval ───────────────────────────────────────────

def test_non_streaming_approval_verdict_withholds_the_reply():
    orig = JSONResponse(content={"content": [{"type": "text", "text": "secret-7f3a"}]})
    decision = PolicyDecision(action=PolicyAction.APPROVAL, source="rule", reason="ask", rule_id="r")
    with patch("app.guard.policy.evaluate_composed", return_value=decision):
        out = _apply_response_gate(orig, workspace_id="ws-a", provider="anthropic", model="m",
                                   clerk_user_id="u1", agent_identity_id=None)
    assert out.status_code == 451
    assert json.loads(out.body)["error"]["message"] == FM.RESPONSE_APPROVAL_WITHHELD_MESSAGE
