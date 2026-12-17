"""GET /guard/events/sessions/{hook_session_id}/origin — one session's origin and activity.

Gateway requests and hook tool calls share ``hook_session_id``; this returns
where the session ran (host, OS, device, client, IP) with its events interleaved.
"""
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.auth import check_permission, get_user_id, get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard.models import GuardAuditEvent

log = structlog.get_logger("app.modules.guard.routers.events_origin")
router = APIRouter(prefix="/guard/events", tags=["guard"])

SESSION_ORIGIN_MAX_EVENTS = 500
ORIGIN_KEYS = ("hostname", "os_info", "device_id", "client_version", "client_ip", "ai_tool")


def _can_view_all(db: Session, user_id: str, workspace_id: str) -> bool:
    try:
        check_permission(user_id=user_id, workspace_id=workspace_id, credentials=None,
                         db=db, permission="guard.activity.view_all")
        return True
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        return False


@router.get("/sessions/{hook_session_id}/origin")
def get_session_origin(
    hook_session_id: str,
    limit: int = Query(default=200, ge=1, le=SESSION_ORIGIN_MAX_EVENTS),
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str = Depends(get_user_id),
    _: str = Depends(require_permission("guard.activity.view_own")),
):
    if len(hook_session_id) > 128:
        raise HTTPException(status_code=422, detail="hook_session_id too long")
    q = db.query(GuardAuditEvent).filter(
        GuardAuditEvent.workspace_id == workspace_id,
        GuardAuditEvent.hook_session_id == hook_session_id,
    )
    if not _can_view_all(db, user_id, str(workspace_id)):
        q = q.filter(GuardAuditEvent.clerk_user_id == user_id)
    rows = q.order_by(GuardAuditEvent.ts.desc(), GuardAuditEvent.id.desc()).limit(limit).all()
    if not rows:
        raise HTTPException(status_code=404, detail="session_not_found")
    origin: dict = {}
    for key in ORIGIN_KEYS:  # newest non-null value wins
        origin[key] = next((getattr(r, key) for r in rows if getattr(r, key, None)), None)
    sources: dict[str, int] = {}
    for r in rows:
        sources[r.source or "hook"] = sources.get(r.source or "hook", 0) + 1
    return {
        "hook_session_id": hook_session_id,
        "origin": origin,
        "user_email": next((r.user_email for r in rows if r.user_email), None),
        "first_seen": rows[-1].ts.isoformat(),
        "last_seen": rows[0].ts.isoformat(),
        "event_count": len(rows),
        "sources": sources,
        "events": [
            {"id": str(r.id), "ts": r.ts.isoformat(), "source": r.source or "hook",
             "tool_call": r.tool_call, "provider": r.provider, "model": r.model,
             "decision": r.decision, "rule_id": r.rule_id}
            for r in reversed(rows)
        ],
    }


DEVICES_SCAN_ROWS = 5000
DEVICES_MAX = 200


@router.get("/devices")
def list_devices(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str = Depends(get_user_id),
    _: str = Depends(require_permission("guard.activity.view_own")),
):
    """Devices seen in audit events: latest hostname/OS/client, last seen, event count.

    Folded from the newest ``DEVICES_SCAN_ROWS`` events that carry a device id, so
    the cost is bounded. Members without ``guard.activity.view_all`` see their own.
    """
    q = db.query(GuardAuditEvent).filter(
        GuardAuditEvent.workspace_id == workspace_id, GuardAuditEvent.device_id.isnot(None))
    if not _can_view_all(db, user_id, str(workspace_id)):
        q = q.filter(GuardAuditEvent.clerk_user_id == user_id)
    rows = q.order_by(GuardAuditEvent.ts.desc()).limit(DEVICES_SCAN_ROWS).all()
    devices: dict[str, dict] = {}
    for r in rows:  # newest first: first sighting carries the latest values
        d = devices.setdefault(r.device_id, {
            "device_id": r.device_id, "hostname": None, "os_info": None, "ai_tool": None,
            "client_version": None, "last_seen": r.ts.isoformat(), "event_count": 0})
        d["event_count"] += 1
        for key in ("hostname", "os_info", "ai_tool", "client_version"):
            if d[key] is None and getattr(r, key, None):
                d[key] = getattr(r, key)
    return list(devices.values())[:DEVICES_MAX]
