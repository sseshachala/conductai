"""Approval gate for in-process tool dispatch (Conduct MCP server, Lens adapter).

When the composed policy returns APPROVAL, the tool may run only by consuming
a bound, single-use approval for this exact call (#2687). Neither surface can
wait, so a missing decision is an explicit "approval pending" deny carrying
the request id and link; storage errors deny (fail closed).
"""
from __future__ import annotations

from typing import Any

import structlog

from app.modules.guard import approval_binding as binding
from app.modules.guard import approval_constants as C

log = structlog.get_logger(__name__)


def _rule(decision: Any) -> dict:
    extras = getattr(decision, "extras", None) or {}
    rule = extras.get("rule") if isinstance(extras.get("rule"), dict) else {}
    return {
        **rule,
        "id": getattr(decision, "rule_id", None) or rule.get("id") or rule.get("rule_id") or "unknown",
        "message": getattr(decision, "reason", None) or rule.get("message"),
    }


def gate_tool_call(
    *,
    workspace_id: str,
    clerk_user_id: str | None,
    token: str | None,
    user_email: str | None,
    session_id: str | None,
    surface: str,
    tool_name: str,
    arguments: dict,
    decision: Any,
) -> binding.Gate:
    from app.core.database import SessionLocal

    try:
        with SessionLocal() as db:
            return binding.gate(
                db,
                workspace_id=workspace_id,
                actor=binding.actor_key(clerk_user_id, token),
                surface=surface,
                rule=_rule(decision),
                tool_name=tool_name,
                tool_input=arguments,
                requester_email=user_email,
                requester_user_id=clerk_user_id,
                session_id=session_id,
            )
    except Exception as exc:  # noqa: BLE001 — any storage failure must deny
        log.warning("mcp.approval_gate.failed", tool=tool_name, err=type(exc).__name__)
        return binding.Gate(C.GATE_DENIED, reason="approval service unavailable")


def describe(gate: binding.Gate) -> tuple[str, dict]:
    """Human text plus machine-readable fields for a non-proceed gate."""
    row = gate.row
    if gate.verdict == C.GATE_PENDING and row is not None:
        from app.modules.guard.approval import approval_url

        return binding.pending_message(row), {
            "approval_request_id": str(row.id),
            "approval_url": approval_url(row.id),
            "expires_at": row.timeout_at.isoformat(),
            "retry_hint": C.RETRY_HINT,
        }
    return (f"Approval not honored: {gate.reason or 'denied'}. The tool was not executed.",
            {"approval_request_id": str(row.id) if row is not None else None})
