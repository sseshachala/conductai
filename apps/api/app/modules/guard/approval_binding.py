"""Bound, single-use Guard approvals shared by every surface (#2687).

An approval is honored only for the exact request it was created for:

* the same workspace and actor (Clerk user, else a fingerprint of the
  machine credential),
* the same rule and canonical action payload hash,
* the same effective policy version as when the request was created,
* the same surface, and
* before ``timeout_at``.

An approved row is consumed exactly once by a conditional UPDATE, so
concurrent retries cannot both proceed. Rejected and revoked rows are terminal
and keep denying the identical action until they expire.

Callers: the CLI hook endpoints (``routers/approvals.py``), MCP
``guard_check`` (``mcp_impls.py``), the Conduct MCP server and the Lens adapter.
"""
from __future__ import annotations

import hashlib
import json
import uuid as _uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.modules.guard import approval as _approval
from app.modules.guard import approval_constants as C
from app.modules.guard.models import GuardApprovalRequest

log = structlog.get_logger(__name__)


@dataclass
class Gate:
    """One surface-neutral approval outcome."""

    verdict: str
    row: GuardApprovalRequest | None = None
    reason: str | None = None
    created: bool = False

    @property
    def proceed(self) -> bool:
        return self.verdict == C.GATE_PROCEED


def normalize_surface(surface: str | None) -> str:
    label = (surface or "unknown").strip().lower().replace("_", "-")[:50] or "unknown"
    return C.SURFACE_ALIASES.get(label, label)


def actor_key(user_id: str | None, token: str | None = None) -> str | None:
    """Stable requester identity. Never stores a raw credential."""
    if user_id:
        return f"user:{user_id}"[:255]
    if token:
        return "token:" + hashlib.sha256(token.encode()).hexdigest()[:40]
    return None


def action_hash(tool_name: str | None, tool_input: Any) -> str:
    """Canonical SHA-256 of the action, computed before redaction."""
    canonical = json.dumps(
        {"tool": (tool_name or "").strip().lower(), "input": tool_input or {}},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str,
    )
    return hashlib.sha256(f"{C.ACTION_HASH_DOMAIN}\n{canonical}".encode()).hexdigest()


def policy_version(db: Session, workspace_id: _uuid.UUID, persona: str = "agent") -> str:
    """Effective policy version hash; empty when no policy is cached yet."""
    return _approval.get_policy_hash(db, workspace_id, persona) or ""


def client_wait_sec(row: GuardApprovalRequest, surface: str | None, now: datetime | None = None) -> int:
    """How long this surface's client may block waiting for a decision."""
    allowed = C.SURFACE_CLIENT_WAIT_SEC.get(normalize_surface(surface), 0)
    if row.status != C.STATUS_PENDING or allowed <= 0:
        return 0
    remaining = int((row.timeout_at - (now or datetime.now(timezone.utc))).total_seconds())
    return max(0, min(allowed, remaining))


def consume(db: Session, row: GuardApprovalRequest, *, actor: str, surface: str, digest: str,
            version: str, now: datetime | None = None) -> bool:
    """Atomically mark an approved row as used. Only one caller can win."""
    ts = now or datetime.now(timezone.utc)
    T = GuardApprovalRequest
    won = db.execute(
        update(T)
        .where(
            T.id == row.id,
            T.workspace_id == row.workspace_id,
            T.status == C.STATUS_APPROVED,
            T.consumed_at.is_(None),
            T.timeout_at > ts,
            T.requester_actor == actor,
            T.action_hash == digest,
            T.policy_version == version,
            T.surface == normalize_surface(surface),
        )
        .values(consumed_at=ts)
        .returning(T.id)
        .execution_options(synchronize_session=False)
    ).first() is not None
    db.commit()
    db.refresh(row)
    log.info("guard.approval.consume", request_id=str(row.id), workspace_id=str(row.workspace_id),
             won=won)
    return won


def _evaluate(db: Session, row: GuardApprovalRequest, *, actor: str, surface: str, digest: str,
              version: str, now: datetime) -> Gate | None:
    """Outcome for one candidate row, or None when the row cannot be honored."""
    row = _approval.sweep_if_timed_out(db, row, now=now)
    if row.timeout_at <= now or row.policy_version != version:
        return None  # expired or bound to a stale policy version
    if row.status == C.STATUS_APPROVED and row.consumed_at is None:
        if consume(db, row, actor=actor, surface=surface, digest=digest, version=version, now=now):
            return Gate(C.GATE_PROCEED, row)
        return None  # a concurrent consumer won; never reuse
    if row.status == C.STATUS_PENDING:
        return Gate(C.GATE_PENDING, row)
    if row.status in C.TERMINAL_DENY_STATUSES:
        return Gate(C.GATE_DENIED, row, reason=f"approval request was {row.status}")
    return None


def _candidates(db: Session, *, workspace_id: _uuid.UUID, actor: str, surface: str,
                rule_id: str, digest: str) -> list[GuardApprovalRequest]:
    T = GuardApprovalRequest
    return (
        db.query(T)
        .filter(
            T.workspace_id == workspace_id,
            T.requester_actor == actor,
            T.surface == surface,
            T.rule_id == rule_id,
            T.action_hash == digest,
            T.consumed_at.is_(None),
        )
        .order_by(T.created_at.desc())
        .limit(C.CANDIDATE_LIMIT)
        .all()
    )


def gate(
    db: Session,
    *,
    workspace_id: str | _uuid.UUID,
    actor: str | None,
    surface: str | None,
    rule: dict,
    tool_name: str | None,
    tool_input: dict | None,
    requester_email: str | None = None,
    requester_user_id: str | None = None,
    requester_agent_ident: str | None = None,
    session_id: str | None = None,
    persona: str = "agent",
    notify: bool = True,
    display_input: dict | None = None,
    now: datetime | None = None,
) -> Gate:
    """Resolve an approval-required action: consume, keep waiting, deny, or create.

    The hash always covers the full ``tool_input``; ``display_input`` (when
    given) is what the approver sees, after the usual secret redaction."""
    ws = workspace_id if isinstance(workspace_id, _uuid.UUID) else _uuid.UUID(str(workspace_id))
    if not actor:
        return Gate(C.GATE_DENIED, reason="approval requires an attributable requester identity")
    ts = now or datetime.now(timezone.utc)
    label = normalize_surface(surface)
    digest = action_hash(tool_name, tool_input)
    version = policy_version(db, ws, persona)
    rule_id = str(rule.get("id") or rule.get("rule_id") or "unknown")
    for row in _candidates(db, workspace_id=ws, actor=actor, surface=label, rule_id=rule_id, digest=digest):
        outcome = _evaluate(db, row, actor=actor, surface=label, digest=digest, version=version, now=ts)
        if outcome is not None:
            return outcome
    row = _approval.create_approval_request(
        db, workspace_id=ws, rule=rule, tool_name=tool_name,
        tool_input=tool_input if display_input is None else display_input,
        requester_email=requester_email, requester_user_id=requester_user_id,
        requester_agent_ident=requester_agent_ident, surface=label, session_id=session_id,
        binding={"requester_actor": actor, "action_hash": digest, "policy_version": version},
        now=ts,
    )
    if notify:
        _approval.dispatch_approval_notifications(db, row)
    return Gate(C.GATE_PENDING, row, created=True)


def redeem(db: Session, row: GuardApprovalRequest, *, actor: str | None, surface: str | None,
           tool_name: str | None, tool_input: dict | None, persona: str = "agent",
           now: datetime | None = None) -> Gate:
    """Re-check one known request (client polling); never creates a new one."""
    ts = now or datetime.now(timezone.utc)
    if not actor or row.requester_actor != actor:
        return Gate(C.GATE_DENIED, row, reason="approval belongs to a different requester")
    digest = action_hash(tool_name, tool_input)
    if row.action_hash != digest or row.surface != normalize_surface(surface):
        return Gate(C.GATE_DENIED, row, reason="approval is bound to a different action or surface")
    version = policy_version(db, row.workspace_id, persona)
    outcome = _evaluate(db, row, actor=actor, surface=surface or "", digest=digest, version=version, now=ts)
    if outcome is not None:
        return outcome
    if row.status == C.STATUS_TIMED_OUT or row.timeout_at <= ts:
        return Gate(C.GATE_DENIED, row, reason="approval request expired")
    if row.policy_version != version:
        return Gate(C.GATE_DENIED, row, reason="policy changed since the request; request approval again")
    return Gate(C.GATE_DENIED, row, reason="approval was already used")


def pending_message(row: GuardApprovalRequest) -> str:
    """Explicit fail-closed text for surfaces that cannot wait.

    Starts with the stable ``PENDING approval`` marker that the SDK guards
    (LiteLLM, NeMo) and hooks parse; see ``approval.pending_marker``."""
    expires = row.timeout_at.isoformat() if row.timeout_at else "unknown"
    return (
        f"PENDING approval — {row.rule_message or 'policy requires human approval'}\n"
        f"rule: {row.rule_id}\n"
        f"request: {row.id}\n"
        f"decide: {_approval.approval_url(row.id)}\n"
        f"expires: {expires}\n"
        f"The action was not executed. {C.RETRY_HINT}"
    )


def revoke(db: Session, row: GuardApprovalRequest, *, revoker_email: str | None,
           revoker_user_id: str | None, reason: str | None, now: datetime | None = None) -> bool:
    """Terminally revoke a pending or approved-but-unused approval."""
    ts = now or datetime.now(timezone.utc)
    T = GuardApprovalRequest
    won = db.execute(
        update(T)
        .where(T.id == row.id, T.workspace_id == row.workspace_id, T.consumed_at.is_(None),
               T.status.in_((C.STATUS_PENDING, C.STATUS_APPROVED)))
        .values(status=C.STATUS_REVOKED, revoked_at=ts, revoked_by_email=revoker_email,
                revoked_by_user_id=revoker_user_id, revoked_reason=reason)
        .returning(T.id)
        .execution_options(synchronize_session=False)
    ).first() is not None
    db.commit()
    db.refresh(row)
    log.info("guard.approval.revoke", request_id=str(row.id), workspace_id=str(row.workspace_id),
             won=won)
    return won


def lifecycle_state(row: GuardApprovalRequest) -> str:
    """Human lifecycle label: pending, approved, used, rejected, revoked or expired."""
    if row.status == C.STATUS_APPROVED and row.consumed_at is not None:
        return C.STATE_USED
    if row.status == C.STATUS_TIMED_OUT:
        return C.STATE_EXPIRED
    return row.status


def display_actor(actor: str | None) -> str | None:
    """Requester key safe to show approvers: machine fingerprints are shortened."""
    if not actor:
        return None
    kind, _, value = actor.partition(":")
    if kind == "token" and value:
        return f"token:{value[:C.ACTOR_FINGERPRINT_DISPLAY_CHARS]}"
    return actor
