"""Bound, single-use approvals for workflow brain-block tool calls (#2687).

A Guard rule with ``action: approval`` that matches a brain tool call (MCP or
built-in) lets the call run only by consuming an approval through the shared
``approval_binding.gate``: same workspace, requester, rule, canonical
arguments, policy version and surface (``workflow-agent``), used once, before
expiry. A brain block cannot wait inside a turn, so a missing decision is an
explicit ``[approval_pending]`` tool result with the request id and link.
Any storage or lookup error denies; the tool never runs by default.

Requester identity comes from ``runs.triggered_by`` (server-set, never run
state): a Clerk user for human-started runs, otherwise the workflow itself.
"""
from __future__ import annotations

import uuid as _uuid

import structlog

from app.modules.guard import approval_binding as binding
from app.modules.guard import approval_constants as C

log = structlog.get_logger(__name__)


def runtime_actor(triggered_by: str | None, workflow_id: str | None) -> str | None:
    """Requester key for a run: the human who started it, else the workflow."""
    trigger = (triggered_by or "").strip()
    if trigger.startswith(C.CLERK_USER_ID_PREFIX):
        return binding.actor_key(trigger)
    if workflow_id:
        return f"{C.WORKFLOW_ACTOR_PREFIX}{workflow_id}"[:255]
    return None


def _triggered_by(db, run_id: str | None, workspace_id: _uuid.UUID) -> str | None:
    if not run_id:
        return None
    from sqlalchemy import text

    return db.execute(
        text("SELECT triggered_by FROM runs WHERE id = :id AND workspace_id = :ws"),
        {"id": _uuid.UUID(str(run_id)), "ws": workspace_id},
    ).scalar()


def gate_runtime_tool(
    *,
    workspace_id: str,
    run_id: str | None,
    workflow_id: str | None,
    user_email: str | None,
    tool_name: str,
    tool_input: dict | None,
    rule: dict,
) -> binding.Gate:
    """Consume, keep pending, deny or create. Never raises; errors deny."""
    from app.core.database import SessionLocal

    try:
        ws = _uuid.UUID(str(workspace_id))
        with SessionLocal() as db:
            trigger = _triggered_by(db, run_id, ws)
            actor = runtime_actor(trigger, workflow_id)
            user_id = trigger if actor and actor.startswith("user:") else None
            return binding.gate(
                db,
                workspace_id=ws,
                actor=actor,
                surface=C.SURFACE_WORKFLOW_AGENT,
                rule=rule,
                tool_name=tool_name,
                tool_input=tool_input or {},
                requester_email=user_email,
                requester_user_id=user_id,
                requester_agent_ident=f"{C.WORKFLOW_ACTOR_PREFIX}{workflow_id}" if workflow_id else None,
                session_id=str(run_id) if run_id else None,
            )
    except Exception as exc:  # noqa: BLE001 - any failure must deny (fail closed)
        log.warning("brain.approval_gate.failed", tool=tool_name, err=type(exc).__name__)
        return binding.Gate(C.GATE_DENIED, reason="approval service unavailable")


def blocked_result(gate: binding.Gate) -> str | None:
    """Tool result for a call that may not run, or None when it may proceed."""
    if gate.proceed:
        return None
    from app.mcp.approval_gate import describe

    text, _fields = describe(gate)
    prefix = C.RUNTIME_PENDING_PREFIX if gate.verdict == C.GATE_PENDING else C.RUNTIME_DENIED_PREFIX
    return f"{prefix} {text}"
