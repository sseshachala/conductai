"""Refuse the pre-0.20 CLI approval flow (#2687).

conduct-cli 0.11 - 0.19 created a request with ``POST /guard/approvals``
(raw surface ``claude_code_hook``) and then polled ``GET /guard/approvals/{id}``
until ``status`` was ``approved``, ``rejected`` or ``timed_out``. It never
consumed the approval, so an approver's credential could run the same action
more than once. Those clients cannot be changed, so the server answers them
in a way they treat as a denial:

* a terminal ``rejected`` row is returned, so the old poll reads ``rejected``
  and blocks the tool call (a missing ``id`` would read as "unavailable",
  which the old client allows when the workspace fail mode is ``fail_open``);
* the row has no action hash, so no gate can reuse or consume it, and it
  never blocks the same action from an upgraded client;
* approvers are not notified; the row shows the upgrade instruction as its
  decision reason on the Approvals page.
"""
from __future__ import annotations

import uuid as _uuid
from datetime import datetime, timezone

import structlog
from sqlalchemy.orm import Session

from app.modules.guard import approval_constants as C
from app.modules.guard.approval import _snapshot_input
from app.modules.guard.approval_binding import Gate
from app.modules.guard.models import GuardApprovalRequest, GuardAuditEvent, chain_begin, chain_seal, get_policy_hash

log = structlog.get_logger(__name__)


def is_legacy_client(raw_surface: str | None) -> bool:
    """True for the exact raw surface only pre-0.20 hooks send."""
    return (raw_surface or "") in C.LEGACY_CLIENT_SURFACES


def refuse(
    db: Session,
    *,
    workspace_id: str | _uuid.UUID,
    actor: str | None,
    rule: dict,
    tool_name: str | None,
    tool_input: dict | None,
    requester_email: str | None = None,
    requester_user_id: str | None = None,
    session_id: str | None = None,
    now: datetime | None = None,
) -> Gate:
    """Store a terminal, unbound ``rejected`` request and return a denial."""
    ws = workspace_id if isinstance(workspace_id, _uuid.UUID) else _uuid.UUID(str(workspace_id))
    ts = now or datetime.now(timezone.utc)
    row = GuardApprovalRequest(
        workspace_id=ws,
        rule_id=str(rule.get("id") or rule.get("rule_id") or "unknown"),
        rule_pack=rule.get("pack"),
        rule_message=rule.get("message"),
        tool_name=tool_name,
        tool_input=_snapshot_input(tool_input),
        requester_email=requester_email,
        requester_user_id=requester_user_id,
        surface=C.LEGACY_SURFACE_LABEL,
        session_id=session_id,
        approval_type="any_authorized",
        status=C.STATUS_REJECTED,
        decided_reason=C.LEGACY_CLIENT_REASON,
        decided_at=ts,
        latency_ms=0,
        created_at=ts,
        timeout_at=ts,
        requester_actor=actor,
    )
    db.add(row)
    db.commit()  # the refusal row first: an audit failure must not lose it
    try:
        chain_ts, prev_h = chain_begin(db, ws)
        db.add(chain_seal(GuardAuditEvent(
            workspace_id=ws,
            ai_tool=C.LEGACY_SURFACE_LABEL,
            tool_call=tool_name,
            source="hook",
            input_summary=C.LEGACY_CLIENT_REASON[:500],
            decision="blocked",
            rule_id=row.rule_id,
            rule_message=row.rule_message,
            ts=chain_ts,
            user_email=requester_email,
            previous_hash=prev_h,
            policy_hash=get_policy_hash(db, ws),
        )))
        db.commit()
    except Exception as exc:  # audit must never turn the refusal into an allow
        db.rollback()
        log.warning("guard.approval.legacy_audit_failed", error_type=type(exc).__name__)
    db.refresh(row)
    log.info("guard.approval.legacy_client_refused", request_id=str(row.id), workspace_id=str(ws),
             rule_id=row.rule_id)
    return Gate(C.GATE_DENIED, row, reason=C.LEGACY_CLIENT_REASON)
