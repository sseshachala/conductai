"""ConductGuard approval endpoints (#1140).

HITL API for Guard rules with action=approval. Creation is internal (called
from mcp.py/proxy.py/guard_block.py); these endpoints let a human list,
inspect, stream, and decide requests.

Endpoints
---------
GET    /guard/approvals?status=pending           — inbox (perm: platform.approvals.decide)
GET    /guard/approvals/{id}                     — detail + lazy timeout sweep
POST   /guard/approvals/{id}/decide              — approve or reject (peer-check enforced)
POST   /guard/approvals/{id}/revoke              — revoke pending/approved-unused (terminal)
GET    /guard/approvals/{id}/stream              — SSE, waits for status change

Requester endpoints (create/gate and redeem) live in approvals_requester.py.
"""
from __future__ import annotations

import asyncio
import json
import uuid as _uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.auth import (
    get_clerk_user_email,
    get_user_id,
    get_user_workspace_role,
    get_workspace_id,
    require_permission,
)
from app.core.database import get_db
from app.models.run import Run, RunEvent
from app.modules.guard.approval_binding import display_actor, lifecycle_state
from app.modules.guard.approval import (
    apply_decision,
    approval_url,
    can_decide,
    sweep_if_timed_out,
)
from app.modules.guard.models import GuardApprovalRequest

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/guard/approvals", tags=["guard-approvals"])


# ── Pydantic ─────────────────────────────────────────────────────────────────

class ApprovalOut(BaseModel):
    id: str
    workspace_id: str
    rule_id: str
    rule_pack: str | None
    rule_message: str | None
    tool_name: str | None
    tool_input: dict
    requester_email: str | None
    requester_agent_ident: str | None
    surface: str
    session_id: str | None
    source_run_id: str | None
    source_block_id: str | None
    approval_group: str | None
    approval_type: str
    status: str
    decided_by_email: str | None
    decided_reason: str | None
    decided_at: datetime | None
    latency_ms: int | None
    created_at: datetime
    timeout_at: datetime
    url: str
    consumed_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_by_email: str | None = None
    revoked_reason: str | None = None
    # #2687 slice 2: lifecycle label (pending/approved/used/rejected/revoked/
    # expired) and the bound requester (machine fingerprints shortened).
    state: str = "pending"
    requester_actor: str | None = None


class ApprovalCounts(BaseModel):
    """Workspace-wide status counts for the filter pills. Populated
    regardless of the client's active `status` filter so the pills can
    show real numbers for every status, not just the selected one.
    """
    pending: int = 0
    approved: int = 0
    rejected: int = 0
    timed_out: int = 0
    revoked: int = 0
    used: int = 0


class ListOut(BaseModel):
    workspace_id: str
    items: list[ApprovalOut]
    counts: ApprovalCounts


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=2000)


class DecisionOut(BaseModel):
    request: ApprovalOut
    run_resumed: bool


# ── helpers ──────────────────────────────────────────────────────────────────

def _serialize(row: GuardApprovalRequest) -> ApprovalOut:
    return ApprovalOut(
        id=str(row.id),
        workspace_id=str(row.workspace_id),
        rule_id=row.rule_id,
        rule_pack=row.rule_pack,
        rule_message=row.rule_message,
        tool_name=row.tool_name,
        tool_input=row.tool_input or {},
        requester_email=row.requester_email,
        requester_agent_ident=row.requester_agent_ident,
        surface=row.surface,
        session_id=row.session_id,
        source_run_id=str(row.source_run_id) if row.source_run_id else None,
        source_block_id=row.source_block_id,
        approval_group=row.approval_group,
        approval_type=row.approval_type,
        status=row.status,
        decided_by_email=row.decided_by_email,
        decided_reason=row.decided_reason,
        decided_at=row.decided_at,
        latency_ms=row.latency_ms,
        created_at=row.created_at,
        timeout_at=row.timeout_at,
        url=approval_url(row.id),
        consumed_at=row.consumed_at,
        revoked_at=row.revoked_at,
        revoked_by_email=row.revoked_by_email,
        revoked_reason=row.revoked_reason,
        state=lifecycle_state(row),
        requester_actor=display_actor(row.requester_actor),
    )


def _get_row(
    db: Session, req_id: str, workspace_id: str, *, for_update: bool = False
) -> GuardApprovalRequest:
    try:
        req_uuid = _uuid.UUID(req_id)
        ws_uuid = _uuid.UUID(workspace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid id")
    q = db.query(GuardApprovalRequest).filter(
        GuardApprovalRequest.id == req_uuid,
        GuardApprovalRequest.workspace_id == ws_uuid,
    )
    if for_update:
        # ponytail: Postgres row-level lock — concurrent decides serialize on
        # commit; the loser reads the fresh non-pending status and 409s.
        q = q.with_for_update()
    row = q.first()
    if not row:
        raise HTTPException(status_code=404, detail="approval request not found")
    return row


def _resume_workflow_run(
    db: Session,
    row: GuardApprovalRequest,
    *,
    decision: str,
    decider_email: str | None,
) -> bool:
    """When the approval was triggered from inside a workflow run, mirror the
    existing DSL approve_run flow so the run resumes (approved) or terminates
    (rejected). Returns True when a run was actually resumed/cancelled."""
    if not row.source_run_id or not row.source_block_id:
        return False

    run = db.query(Run).filter(Run.id == row.source_run_id).first()
    if not run:
        return False

    from sqlalchemy import text as _text
    if decision == "approved":
        state = dict(run.state or {})
        state[f"__approval_{row.source_block_id}"] = "approved"
        state[f"__approval_id_{row.source_block_id}"] = str(row.id)
        if decider_email:
            state[f"__approver_{row.source_block_id}"] = decider_email

        cas = db.execute(
            _text(
                "UPDATE runs SET status='pending', paused_at=NULL, state=CAST(:state AS jsonb) "
                "WHERE id=:id AND status='paused' "
                "RETURNING id"
            ),
            {"state": json.dumps(state), "id": str(row.source_run_id)},
        ).fetchone()
        if not cas:
            # Run already resumed by another decider or terminal — still record
            # the decision on the approval row but don't try to re-enqueue.
            log.warning(
                "guard.approval.resume_cas_miss",
                run_id=str(row.source_run_id),
                request_id=str(row.id),
            )
            return False

        db.add(RunEvent(
            run_id=row.source_run_id,
            block_id=row.source_block_id,
            kind="approval_received",
            payload={
                "decision": decision,
                "approver": decider_email,
                "approval_id": str(row.id),
                "source": "guard.rule",
                "rule_id": row.rule_id,
            },
        ))
        db.commit()
        try:
            from app.routers.runs import _enqueue_run, publish_run_event
            _enqueue_run(str(row.source_run_id))
            publish_run_event(str(row.source_run_id))
        except Exception as exc:
            log.warning("guard.approval.enqueue_failed", err=str(exc), run_id=str(row.source_run_id))
        return True

    # rejected — cancel the run so it doesn't sit paused forever.
    cas = db.execute(
        _text(
            "UPDATE runs SET status='cancelled', completed_at=:now, paused_at=NULL "
            "WHERE id=:id AND status='paused' "
            "RETURNING id"
        ),
        {"id": str(row.source_run_id), "now": datetime.now(timezone.utc)},
    ).fetchone()
    if not cas:
        return False
    db.add(RunEvent(
        run_id=row.source_run_id,
        block_id=row.source_block_id,
        kind="approval_received",
        payload={
            "decision": decision,
            "approver": decider_email,
            "approval_id": str(row.id),
            "source": "guard.rule",
            "rule_id": row.rule_id,
        },
    ))
    db.commit()
    try:
        from app.routers.runs import publish_run_event
        publish_run_event(str(row.source_run_id))
    except Exception:
        pass
    return True


# ── endpoints ────────────────────────────────────────────────────────────────


@router.get("", response_model=ListOut)
def list_approvals(
    status: str = Query("pending", pattern="^(pending|approved|used|rejected|timed_out|revoked|all)$"),
    limit: int = Query(50, ge=1, le=200),
    workspace_id: str = Depends(get_workspace_id),
    db: Session = Depends(get_db),
    _: str = Depends(require_permission("platform.approvals.decide")),
) -> ListOut:
    try:
        ws = _uuid.UUID(workspace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid workspace_id")

    T = GuardApprovalRequest
    q = db.query(T).filter(T.workspace_id == ws)
    # "approved" = approved and still unused; "used" = approved and consumed (#2687).
    if status == "used":
        q = q.filter(T.status == "approved", T.consumed_at.isnot(None))
    elif status == "approved":
        q = q.filter(T.status == "approved", T.consumed_at.is_(None))
    elif status != "all":
        q = q.filter(T.status == status)
    rows = q.order_by(GuardApprovalRequest.created_at.desc()).limit(limit).all()

    # Lazy timeout sweep so the inbox never shows a stale "pending" row.
    # Reviewer P2 (round 2): the sweep MUTATES status in-place. If the
    # client filtered for status='pending', the swept rows now carry
    # status='timed_out' but were still in the returned list — so any
    # UI that trusts the requested filter would render Approve/Reject
    # buttons on a row the backend will 409 on. Re-filter after the
    # sweep to match what the client asked for.
    if status in ("pending", "all"):
        now = datetime.now(timezone.utc)
        for r in rows:
            if r.status == "pending" and r.timeout_at <= now:
                sweep_if_timed_out(db, r, now=now)
    if status == "pending":
        rows = [r for r in rows if r.status == "pending"]

    # Workspace-wide status counts for the filter pills. One GROUP BY
    # query independent of the client's status filter — otherwise the
    # pills always show 0 for inactive statuses (#1887).
    used_expr = T.consumed_at.isnot(None)
    count_rows = (
        db.query(T.status, used_expr, func.count(T.id))
        .filter(T.workspace_id == ws)
        .group_by(T.status, used_expr)
        .all()
    )
    counts_map: dict[str, int] = {}
    for s, used, n in count_rows:
        key = "used" if s == "approved" and used else s
        counts_map[key] = counts_map.get(key, 0) + int(n)
    counts = ApprovalCounts(
        pending=counts_map.get("pending", 0),
        approved=counts_map.get("approved", 0),
        used=counts_map.get("used", 0),
        rejected=counts_map.get("rejected", 0),
        timed_out=counts_map.get("timed_out", 0),
        revoked=counts_map.get("revoked", 0),
    )

    return ListOut(
        workspace_id=workspace_id,
        items=[_serialize(r) for r in rows],
        counts=counts,
    )


@router.get("/{request_id}", response_model=ApprovalOut)
def get_approval(
    request_id: str,
    workspace_id: str = Depends(get_workspace_id),
    db: Session = Depends(get_db),
    _: str = Depends(require_permission("platform.approvals.decide")),
) -> ApprovalOut:
    row = _get_row(db, request_id, workspace_id)
    row = sweep_if_timed_out(db, row)
    return _serialize(row)


@router.post("/{request_id}/decide", response_model=DecisionOut)
def decide_approval(
    request_id: str,
    body: DecisionIn,
    workspace_id: str = Depends(get_workspace_id),
    user_id: Annotated[str | None, Depends(get_user_id)] = None,
    role: Annotated[str, Depends(get_user_workspace_role)] = "viewer",
    db: Session = Depends(get_db),
    _: str = Depends(require_permission("platform.approvals.decide")),
) -> DecisionOut:
    row = _get_row(db, request_id, workspace_id, for_update=True)
    row = sweep_if_timed_out(db, row)
    if row.status != "pending":
        _STATUS_PHRASE = {
            "approved": "This approval has already been approved.",
            "rejected": "This approval has already been rejected.",
            "timed_out": "This approval has already timed out and can no longer be decided.",
            "revoked": "This approval has been revoked and can no longer be decided.",
        }
        raise HTTPException(
            status_code=409,
            detail=_STATUS_PHRASE.get(row.status, f"This approval is no longer pending ({row.status})."),
        )

    if body.decision == "rejected" and not (body.reason and body.reason.strip()):
        raise HTTPException(status_code=400, detail="A reason is required when rejecting an approval.")

    decider_email = get_clerk_user_email(user_id) if user_id else None

    from app.modules.glens.actor.helpers import ConfirmError, decide_actor_row, is_actor_row
    if is_actor_row(row):
        # Lens/MCP actor proposal: approving must run the action, not just flip status.
        try:
            decide_actor_row(
                db, row, decision=body.decision, workspace_id=workspace_id,
                clerk_user_id=user_id, user_email=decider_email, role=role, reason=body.reason,
            )
        except ConfirmError as e:
            raise HTTPException(status_code=e.status_code, detail=e.detail)
        db.refresh(row)
        return DecisionOut(request=_serialize(row), run_resumed=None)

    ok, reason = can_decide(
        row,
        decider_email=decider_email,
        decider_user_id=user_id,
        decider_role=role,
    )
    if not ok:
        raise HTTPException(status_code=403, detail=reason or "not authorized to decide this approval")

    row = apply_decision(
        db, row,
        decision=body.decision,
        decider_email=decider_email,
        decider_user_id=user_id,
        reason=body.reason,
    )
    run_resumed = _resume_workflow_run(
        db, row, decision=body.decision, decider_email=decider_email,
    )
    return DecisionOut(request=_serialize(row), run_resumed=run_resumed)


class RevokeIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=2000)


@router.post("/{request_id}/revoke", response_model=ApprovalOut)
def revoke_approval(
    request_id: str,
    body: RevokeIn,
    workspace_id: str = Depends(get_workspace_id),
    user_id: Annotated[str | None, Depends(get_user_id)] = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_permission("platform.approvals.decide")),
) -> ApprovalOut:
    """Terminally revoke a pending request, or an approved one not yet used.
    A consumed approval already ran and cannot be revoked (409)."""
    from app.modules.guard.approval_binding import revoke

    row = _get_row(db, request_id, workspace_id)
    row = sweep_if_timed_out(db, row)
    if not revoke(
        db, row,
        revoker_email=get_clerk_user_email(user_id) if user_id else None,
        revoker_user_id=user_id,
        reason=body.reason.strip(),
    ):
        state = "already used" if row.consumed_at is not None else row.status
        raise HTTPException(status_code=409, detail=f"This approval cannot be revoked ({state}).")
    return _serialize(row)


@router.get("/{request_id}/stream")
def stream_approval(
    request_id: str,
    workspace_id: str = Query(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_permission("platform.approvals.decide")),
):
    """Server-sent events. Emits one line whenever the row's status changes.
    Timeout after 5min so long-poll clients (CLI hook) can reconnect. Uses
    a simple DB poll every 2s — cheap enough for the low volume of concurrent
    approval streams we expect (typically 1–2 per workspace)."""
    row = _get_row(db, request_id, workspace_id)

    async def event_generator():
        yield f"data: {json.dumps({'status': row.status, 'id': str(row.id)})}\n\n"
        if row.status != "pending":
            yield "data: [DONE]\n\n"
            return

        last_status = row.status
        # Bound the stream to keep long-poll clients honest.
        for _ in range(150):  # 150 * 2s = 5 minutes
            await asyncio.sleep(2.0)
            fresh = db.query(GuardApprovalRequest).filter(
                GuardApprovalRequest.id == row.id,
            ).first()
            if not fresh:
                yield "data: [DONE]\n\n"
                return
            fresh = sweep_if_timed_out(db, fresh)
            if fresh.status != last_status:
                yield f"data: {json.dumps({'status': fresh.status, 'id': str(fresh.id), 'decided_by': fresh.decided_by_email})}\n\n"
                last_status = fresh.status
                if fresh.status != "pending":
                    yield "data: [DONE]\n\n"
                    return
            else:
                yield ": keepalive\n\n"
        yield "data: {\"status\": \"stream_timeout\"}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
