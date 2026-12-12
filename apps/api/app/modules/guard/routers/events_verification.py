"""Verification evidence for one installation (#2696).

Read-only. Returns the caller's own canary decisions for a verification
session and the installation's latest observed (non-canary) hook activity.
Configuration alone is never reported as protection.
"""
from __future__ import annotations

from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import get_user_id, get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.agent_identity.models import AgentIdentity
from app.modules.guard.models import DiscoveredAgent, GuardAuditEvent
from app.modules.guard.verification import (
    INSTALLATION_ID_PATTERN,
    MAX_EVIDENCE_EVENTS,
    ROUTING_META_KEY,
    VERIFY_SESSION_PATTERN,
)

log = structlog.get_logger("app.modules.guard.verification")

router = APIRouter(prefix="/guard/events", tags=["guard"])


def _iso(value):
    return value.isoformat() if value else None


def _installation(db: Session, ws: UUID, device_id: UUID, installation_id: str) -> dict | None:
    row = (
        db.query(DiscoveredAgent)
        .filter(
            DiscoveredAgent.workspace_id == ws,
            DiscoveredAgent.device_id == device_id,
            DiscoveredAgent.installation_id == installation_id,
        )
        .first()
    )
    if row is None:
        return None
    return {
        "installation_id": row.installation_id,
        "framework": row.framework,
        "last_seen_at": _iso(row.last_seen_at),
        "hook_observed_at": _iso(row.hook_observed_at),
        "hook_event_id": str(row.hook_event_id) if row.hook_event_id else None,
    }


def _canary_events(db: Session, ws: UUID, user_id: str, session: str, installation_id: str) -> list[dict]:
    owned = select(AgentIdentity.id).where(
        AgentIdentity.workspace_id == ws, AgentIdentity.owner_user_id == user_id,
    )
    rows = (
        db.query(GuardAuditEvent)
        .filter(
            GuardAuditEvent.workspace_id == ws,
            GuardAuditEvent.hook_session_id == session,
            or_(GuardAuditEvent.clerk_user_id == user_id,
                GuardAuditEvent.agent_identity_id.in_(owned)),
        )
        .order_by(GuardAuditEvent.ts.asc())
        .limit(MAX_EVIDENCE_EVENTS)
        .all()
    )
    events = []
    for event in rows:
        meta = (event.routing_meta or {}).get(ROUTING_META_KEY) or {}
        events.append({
            "id": str(event.id),
            "ts": _iso(event.ts),
            "decision": event.decision,
            "rule_id": event.rule_id,
            "tool_use_id": event.tool_use_id,
            "ai_tool": event.ai_tool,
            "policy_hash": event.policy_hash,
            "installation_matched": meta.get("installation_id") == installation_id,
        })
    return events


@router.get("/verification")
def verification_evidence(
    installation_id: str = Query(..., pattern=INSTALLATION_ID_PATTERN),
    device_id: UUID = Query(...),
    session: str | None = Query(default=None, pattern=VERIFY_SESSION_PATTERN),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str | None = Depends(get_user_id),
    _permission: str = Depends(require_permission("guard.activity.view_own")),
    db: Session = Depends(get_db),
):
    """Own canary decisions plus installation-linked observed hook activity."""
    if not isinstance(user_id, str) or not user_id:
        # Verification is about a person's installation; machine tokens have none.
        raise HTTPException(status_code=403, detail="Verification requires a user-linked credential")
    ws = UUID(str(workspace_id))
    events = _canary_events(db, ws, user_id, session, installation_id) if session else []
    log.info("guard.verification.evidence_read", workspace_id=str(ws),
             has_session=bool(session), events=len(events))
    return {
        "installation": _installation(db, ws, device_id, installation_id),
        "verification": {"session": session, "events": events} if session else None,
    }
