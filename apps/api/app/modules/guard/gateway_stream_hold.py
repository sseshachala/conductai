"""Hold a streamed reply until the response gate has checked it (#2686).

Text a client has already received cannot be recalled, so a streamed reply
can only be blocked if it is held first. Holding costs live streaming, so it
applies only to workspaces whose response rules can block
(``workspace_holds_streamed_replies``). Other workspaces stream unchanged and
keep the end-of-stream scan as telemetry.

While a reply is held the client gets a protocol keep-alive every
``keepalive_seconds`` of silence, measured from the last bytes the *client*
received, so an upstream that is itself sending keep-alives cannot starve it.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import AsyncIterator, Awaitable, Callable

import structlog

from app.modules.guard import fail_mode_constants as FM
from app.modules.guard import gateway_stream_constants as SC
from app.modules.guard.tools_native_stream_gate import _chunks_with_keepalive

log = structlog.get_logger(__name__)

# Result of checking a held reply: None releases it; otherwise
# (error_type, message) withholds it.
Verdict = tuple[str, str] | None


def workspace_holds_streamed_replies(workspace_id: str) -> bool:
    """True when a response-gate rule in this workspace can block or ask for
    approval, and the workspace is not in advisory mode. True when it cannot
    tell: holding is the safe default."""
    try:
        from app.core.database import SessionLocal
        from app.core.workspace_context import set_workspace_rls
        from app.guard.policy import _is_proxy_rule, effective_action
        from app.modules.guard.enforcement import rule_matches_gate
        from app.modules.guard.models import GuardConfig
        from app.modules.guard.policy_engine import canonical_workspace_id, compute_policy

        ws = canonical_workspace_id(workspace_id)
        db = SessionLocal()
        try:
            set_workspace_rls(db, ws)
            cfg = db.query(GuardConfig).filter(GuardConfig.workspace_id == uuid.UUID(str(ws))).first()
            if cfg is not None and cfg.advisory_mode is True:
                return False
            rules = compute_policy(db, uuid.UUID(str(ws)), "proxy")
        finally:
            db.close()
        for rule in rules:
            if not _is_proxy_rule(rule) or not rule_matches_gate(rule, "response"):
                continue
            actions = {effective_action(rule, None), *(rule.get("action_by_source") or {}).values()}
            if actions & {"block", "approval"}:
                return True
        return False
    except Exception as exc:  # noqa: BLE001 - unknown means hold
        log.warning("guard.proxy.stream_hold_lookup_failed", error_type=type(exc).__name__)
        return True


def keepalive_frame(operation: str) -> bytes:
    if operation == SC.OPERATION_ANTHROPIC_MESSAGES:
        return SC.ANTHROPIC_PING_FRAME
    return SC.SSE_COMMENT_KEEPALIVE


def error_frame(operation: str, error_type: str, message: str) -> bytes:
    """A terminal error in the stream's own protocol."""
    error = {"type": error_type, "message": message, "gate": "response"}
    if operation == SC.OPERATION_OPENAI_CHAT:
        return (b"data: " + json.dumps({"error": error}).encode() + b"\n\n" + b"data: [DONE]\n\n")
    body = {"type": "error", "error": error}
    return f"event: error\ndata: {json.dumps(body)}\n\n".encode()


async def hold_and_gate(
    upstream: AsyncIterator[bytes],
    *,
    operation: str,
    check: Callable[[bytes], Awaitable[Verdict]],
    keepalive_seconds: float = SC.TOOL_STREAM_KEEPALIVE_SECONDS,
) -> AsyncIterator[bytes]:
    """Buffer ``upstream``, then release it or replace it with one error frame."""
    keepalive = keepalive_frame(operation)
    held = bytearray()
    last_sent = time.monotonic()
    chunks = _chunks_with_keepalive(upstream, keepalive_seconds)
    try:
        async for chunk in chunks:
            if chunk is not None:
                held.extend(chunk.encode() if isinstance(chunk, str) else chunk)
                if len(held) > SC.STREAM_HOLD_MAX_BYTES:
                    yield error_frame(operation, SC.STREAM_HOLD_BLOCK_ERROR_TYPE, SC.STREAM_HOLD_TOO_LARGE_MESSAGE)
                    return
            if time.monotonic() - last_sent >= keepalive_seconds:
                yield keepalive
                last_sent = time.monotonic()
    finally:
        await chunks.aclose()
    verdict = await check(bytes(held))
    if verdict is not None:
        yield error_frame(operation, *verdict)
        return
    yield bytes(held)


def withheld_verdict(decision) -> Verdict:
    """Map a response-gate decision to a withhold verdict, or None to release."""
    from app.guard.policy_types import PolicyAction

    if decision is None:
        return None
    if decision.action == PolicyAction.BLOCK:
        return SC.STREAM_HOLD_BLOCK_ERROR_TYPE, decision.reason or "Response blocked by ConductGuard response-gate policy."
    if decision.action == PolicyAction.APPROVAL:
        return SC.STREAM_HOLD_BLOCK_ERROR_TYPE, FM.RESPONSE_APPROVAL_WITHHELD_MESSAGE
    return None
