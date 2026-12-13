"""Requester-side Guard approval endpoints (#1140, #2687).

Called by agent surfaces that run outside the API process (the CLI hook for
Claude Code, Codex, Copilot CLI, Cursor and Windsurf). The caller is the
requester: every response is bound to the caller's own identity, so these
endpoints only need the viewer-level ``guard.policies.view`` permission.
Deciding and revoking stay behind ``platform.approvals.decide``.

POST /guard/approvals              — gate an action: consume / wait / deny / create
POST /guard/approvals/{id}/redeem  — re-check one known request while waiting

Pre-0.20 hooks (raw surface ``claude_code_hook``) polled the decider-only
``GET /guard/approvals/{id}`` and never consumed an approval. Their requests
are refused with a terminal ``rejected`` row (``approval_legacy``).
"""
from __future__ import annotations

import uuid as _uuid
from datetime import datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import _bearer, get_clerk_user_email, get_user_id, get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard import approval_binding as binding
from app.modules.guard import approval_constants as C
from app.modules.guard import approval_legacy as legacy
from app.modules.guard.approval import approval_url
from app.modules.guard.models import GuardApprovalRequest

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/guard/approvals", tags=["guard-approvals"])

_PERMISSION = "guard.policies.view"


class CreateApprovalIn(BaseModel):
    rule_id: str = Field(..., max_length=200)
    rule_pack: str | None = None
    rule_message: str | None = None
    tool_name: str | None = None
    tool_input: dict = Field(default_factory=dict)
    surface: str = "unknown"
    session_id: str | None = None
    approval_group: str | None = None
    approval_type: str = "any_authorized"
    approval_timeout_sec: int = Field(default=1800, ge=60, le=86400)


class RedeemIn(BaseModel):
    tool_name: str | None = None
    tool_input: dict = Field(default_factory=dict)
    surface: str = "unknown"


class GateOut(BaseModel):
    """Surface-aware wait contract. ``decision`` is authoritative:
    proceed = consumed now (single use), pending = deny now and retry after
    approval (or wait up to ``client_wait_sec``), denied = do not run."""

    decision: str
    reason: str | None
    id: str | None
    url: str | None
    status: str | None
    rule_id: str | None
    surface: str
    client_wait_sec: int
    expires_at: datetime | None
    consumed: bool
    retry_hint: str
    message: str | None


def _gate_out(gate: binding.Gate, surface: str) -> GateOut:
    row = gate.row
    message = None
    if row is not None and gate.verdict == C.GATE_PENDING:
        message = binding.pending_message(row)
    elif gate.verdict == C.GATE_DENIED:
        message = f"Approval not honored: {gate.reason or 'denied'}. The action was not executed."
    return GateOut(
        decision=gate.verdict,
        reason=gate.reason,
        id=str(row.id) if row is not None else None,
        url=approval_url(row.id) if row is not None else None,
        status=row.status if row is not None else None,
        rule_id=row.rule_id if row is not None else None,
        surface=binding.normalize_surface(surface),
        client_wait_sec=binding.client_wait_sec(row, surface) if row is not None else 0,
        expires_at=row.timeout_at if row is not None else None,
        consumed=bool(row is not None and row.consumed_at is not None and gate.proceed),
        retry_hint=C.RETRY_HINT,
        message=message,
    )


def _actor(user_id: str | None, credentials: HTTPAuthorizationCredentials | None) -> str | None:
    return binding.actor_key(user_id, credentials.credentials if credentials else None)


@router.post("", response_model=GateOut, status_code=201)
def create_approval(
    body: CreateApprovalIn,
    workspace_id: str = Depends(get_workspace_id),
    user_id: Annotated[str | None, Depends(get_user_id)] = None,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_permission(_PERMISSION)),
) -> GateOut:
    """Gate one approval-required action for the calling requester.

    Reuses an existing pending request for the identical bound action instead
    of notifying approvers again; consumes an approved one exactly once."""
    rule = {
        "id": body.rule_id,
        "pack": body.rule_pack,
        "message": body.rule_message,
        "approval_group": body.approval_group,
        "approval_type": body.approval_type,
        "approval_timeout_sec": body.approval_timeout_sec,
    }
    if legacy.is_legacy_client(body.surface):
        gate = legacy.refuse(
            db, workspace_id=workspace_id, actor=_actor(user_id, credentials), rule=rule,
            tool_name=body.tool_name, tool_input=body.tool_input,
            requester_email=get_clerk_user_email(user_id) if user_id else None,
            requester_user_id=user_id, session_id=body.session_id,
        )
        return _gate_out(gate, C.LEGACY_SURFACE_LABEL)
    gate = binding.gate(
        db,
        workspace_id=workspace_id,
        actor=_actor(user_id, credentials),
        surface=body.surface,
        rule=rule,
        tool_name=body.tool_name,
        tool_input=body.tool_input,
        requester_email=get_clerk_user_email(user_id) if user_id else None,
        requester_user_id=user_id,
        session_id=body.session_id,
    )
    log.info("guard.approval.gate", workspace_id=workspace_id, decision=gate.verdict,
             surface=binding.normalize_surface(body.surface), created=gate.created,
             request_id=str(gate.row.id) if gate.row is not None else None)
    return _gate_out(gate, body.surface)


@router.post("/{request_id}/redeem", response_model=GateOut)
def redeem_approval(
    request_id: str,
    body: RedeemIn,
    workspace_id: str = Depends(get_workspace_id),
    user_id: Annotated[str | None, Depends(get_user_id)] = None,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_permission(_PERMISSION)),
) -> GateOut:
    """Poll one request the caller created. Consumes it once when approved."""
    try:
        req_uuid, ws_uuid = _uuid.UUID(request_id), _uuid.UUID(workspace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid id")
    actor = _actor(user_id, credentials)
    row = db.query(GuardApprovalRequest).filter(
        GuardApprovalRequest.id == req_uuid,
        GuardApprovalRequest.workspace_id == ws_uuid,
    ).first()
    # Another requester's (or tenant's) request is indistinguishable from none.
    if row is None or not actor or row.requester_actor != actor:
        raise HTTPException(status_code=404, detail="approval request not found")
    gate = binding.redeem(db, row, actor=actor, surface=body.surface,
                          tool_name=body.tool_name, tool_input=body.tool_input)
    return _gate_out(gate, body.surface)
