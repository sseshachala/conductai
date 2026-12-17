"""
GET /guard/verify/evidence — OWASP Agentic Top 10 coverage + governance grade.
GET /guard/verify/chain   — Walk the SHA-256 hash chain and confirm integrity.
POST /guard/verify/run    — Run adversarial test battery and persist results.
GET /guard/verify/history — Fetch past battery run summaries.

Reads existing guard_config, policies, signing keys, and audit events.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import get_workspace_id, require_permission
from app.core.database import get_db
from app.models.rbac import Role
from app.models.workspace import Workspace
from app.modules.agent_identity.models import AgentIdentity
from app.modules.guard.asi_controls import CONTROLS as _CONTROLS, evaluate as _evaluate_controls
from app.modules.guard.models import (
    GuardAuditEvent,
    GuardConfig,
    GuardSession,
    GuardVerifyRun,
    chain_begin,
    chain_seal,
    WorkspaceCustomRule,
    WorkspaceSigningKey,
    WorkspaceSkillPack,
)
from app.modules.guard.test_battery import run_battery

router = APIRouter(prefix="/guard/verify", tags=["guard"])

# ── ASI control definitions ───────────────────────────────────────────────────
# Taxonomy + predicates live in asi_controls.py (imported as _CONTROLS above).

_GRADES = [
    (85, "A"),
    (65, "B"),
    (45, "C"),
    (25, "D"),
    (0,  "F"),
]


def _grade(score: int) -> str:
    for threshold, letter in _GRADES:
        if score >= threshold:
            return letter
    return "F"


def _org_ws_subquery(db: Session, workspace_id: str):
    """Strict single-workspace scoping. See issue #1564."""
    ws_uuid = uuid.UUID(workspace_id)
    return db.query(Workspace.id).filter(Workspace.id == ws_uuid).subquery()


# ── Schemas ───────────────────────────────────────────────────────────────────

class ControlStatus(BaseModel):
    id: str
    name: str
    status: str        # "active" | "partial" | "missing"
    control: str
    evidence_ref: Optional[str] = None


class EvidenceOut(BaseModel):
    grade: str
    coverage_pct: int
    passed: bool
    score: int
    blocked_24h: int
    events_24h: int
    controls: list[ControlStatus]
    generated_at: str
    workspace_id: str


# ── Endpoint ──────────────────────────────────────────────────────────────────

@router.get("/evidence", response_model=EvidenceOut)
def get_verify_evidence(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
):
    """Compute governance grade + OWASP ASI coverage. Reads existing tables only."""
    ws_uuid = uuid.UUID(workspace_id)
    org_ws  = _org_ws_subquery(db, workspace_id)
    now     = datetime.now(timezone.utc)
    since   = now - timedelta(hours=24)

    gc = db.query(GuardConfig).filter(GuardConfig.workspace_id == ws_uuid).first()

    signing_key = db.query(WorkspaceSigningKey).filter(
        WorkspaceSigningKey.workspace_id == ws_uuid
    ).first()

    policy_count = (
        db.query(WorkspaceCustomRule)
        .filter(WorkspaceCustomRule.workspace_id.in_(org_ws))
        .count()
        + db.query(WorkspaceSkillPack)
        .filter(WorkspaceSkillPack.workspace_id.in_(org_ws))
        .count()
    )

    events_24h = (
        db.query(GuardAuditEvent)
        .filter(
            GuardAuditEvent.workspace_id == ws_uuid,
            GuardAuditEvent.ts >= since,
        )
        .count()
    )

    blocked_24h = (
        db.query(GuardAuditEvent)
        .filter(
            GuardAuditEvent.workspace_id == ws_uuid,
            GuardAuditEvent.ts >= since,
            GuardAuditEvent.decision == "blocked",
        )
        .count()
    )

    # ── Score ──────────────────────────────────────────────────────────────
    score = 0
    guard_active = bool(gc and gc.enforcement_mode in ("block", "warn", "audit"))

    if gc:
        if gc.enforcement_mode == "block":
            score += 30
        elif gc.enforcement_mode == "warn":
            score += 15
        elif gc.enforcement_mode == "audit":
            score += 5

        if gc.fail_mode == "fail_closed":
            score += 15
        if gc.deny_on_error:
            score += 10

    if signing_key:
        score += 15

    if policy_count >= 5:
        score += 20
    elif policy_count > 0:
        score += 10

    if events_24h > 0:
        score += 10

    # ── Controls ───────────────────────────────────────────────────────────
    fail_closed = bool(gc and gc.fail_mode == "fail_closed")

    role_count = (
        db.query(Role).filter(Role.workspace_id == ws_uuid).count()
    )
    agent_identity_count = (
        db.query(AgentIdentity).filter(AgentIdentity.workspace_id == ws_uuid).count()
    )
    sessions_24h = (
        db.query(GuardSession)
        .filter(
            GuardSession.workspace_id == ws_uuid,
            GuardSession.started_at >= since,
        )
        .count()
    )
    # ponytail: O(1) chain-liveness probe — the last event has a non-null
    # entry_hash. Full walk lives at GET /guard/verify/chain; not called here.
    last_event = (
        db.query(GuardAuditEvent.entry_hash)
        .filter(GuardAuditEvent.workspace_id == ws_uuid)
        .order_by(GuardAuditEvent.ts.desc())
        .first()
    )
    chain_live = bool(last_event and last_event.entry_hash)
    guardrails_configured = bool(gc and gc.token_guardrails)

    ctx = SimpleNamespace(
        guard_active=guard_active,
        fail_closed=fail_closed,
        signing_key=bool(signing_key),
        events_24h=events_24h,
        chain_live=chain_live,
        role_count=role_count,
        agent_identity_count=agent_identity_count,
        sessions_24h=sessions_24h,
        guardrails_configured=guardrails_configured,
    )
    controls = [
        ControlStatus(id=asi, name=name, control=control, status=status)
        for asi, name, control, status in _evaluate_controls(ctx)
    ]

    active_count = sum(1 for c in controls if c.status == "active")
    coverage_pct = round(active_count / len(controls) * 100)
    grade        = _grade(score)

    return EvidenceOut(
        grade=grade,
        coverage_pct=coverage_pct,
        passed=(grade in ("A", "B")),
        score=score,
        blocked_24h=blocked_24h,
        events_24h=events_24h,
        controls=controls,
        generated_at=now.isoformat(),
        workspace_id=workspace_id,
    )


# ── Chain integrity ───────────────────────────────────────────────────────────

class ChainVerifyOut(BaseModel):
    valid: bool
    events_checked: int
    broken_at: Optional[str] = None   # ISO timestamp of first broken link
    first_event: Optional[str] = None
    last_event: Optional[str] = None
    verified_at: str
    # Pre-#2518 concurrent-append forks (every entry_hash correct): not tampering.
    known_append_races: int = 0
    known_append_race_details: list[dict] = []
    # Rows from this instant on are fully chained; earlier gateway rows predate chaining (#2518).
    chain_complete_from: Optional[str] = None
    # none | partial | chained | unknown. valid=True with evidence="none" or "partial"
    # means nothing failed, not that everything is covered (#2688).
    evidence: str = "unknown"
    unchained_rows: Optional[int] = None
    in_flight_rows: Optional[int] = None
    # #2839: every break, classified; verified segments. valid stays false while any break exists.
    breaks: list[dict] = []
    breaks_total: int = 0
    breaks_omitted: int = 0
    break_kinds: dict[str, int] = {}
    explained_breaks: int = 0     # hash mismatches fully explained by known post-seal mutations
    unexplained_breaks: int = 0   # everything else: investigate
    segments: list[dict] = []
    segments_total: int = 0
    segments_omitted: int = 0
    verified_rows: int = 0
    verified_continuously_since: Optional[str] = None
    checkpoint_anchor: Optional[dict] = None


@router.get("/chain", response_model=ChainVerifyOut)
def verify_chain(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    from_checkpoint: bool = Query(default=False, description="Start after the latest valid signed checkpoint"),
    _: str = Depends(require_permission("platform.audit_log.view")),
):
    """Walk every audit event in order and recompute the SHA-256 chain, reporting every break.
    Returns valid=True only when no break exists; breaks carry a classification and the
    verified segments are listed."""
    from app.modules.guard.audit_chain_report import report_view
    from app.modules.guard.audit_retention import verify_audit_history
    result = verify_audit_history(db, workspace_id, from_checkpoint=from_checkpoint)
    return ChainVerifyOut(
        valid=result["valid"],
        events_checked=result["total"],
        broken_at=result["broken_at"],
        first_event=result["verified_from"],
        last_event=result["last_event"],
        verified_at=datetime.now(timezone.utc).isoformat(),
        known_append_races=result.get("known_append_races", 0),
        known_append_race_details=result.get("known_append_race_details", []),
        chain_complete_from=result.get("chain_complete_from"),
        evidence=result.get("evidence", "unknown"),
        unchained_rows=result.get("unchained_rows"),
        in_flight_rows=result.get("in_flight_rows"),
        **report_view(result),
    )


# ── Guard Verify v2 — adversarial battery ─────────────────────────────────────

class TestResult(BaseModel):
    asi: str
    name: str
    tool: str
    expected: str
    actual: str
    verdict: str
    matched_rule: Optional[str]


class VerifyRunOut(BaseModel):
    run_id: str
    score: int
    grade: str
    passed_tests: int
    total_tests: int
    results: list[TestResult]
    created_at: str


class VerifyRunSummary(BaseModel):
    run_id: str
    score: int
    grade: str
    passed_tests: int
    total_tests: int
    created_at: str


class VerifyHistoryOut(BaseModel):
    runs: list[VerifyRunSummary]


@router.post("/run", response_model=VerifyRunOut)
def run_verify_battery(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
):
    """Execute the adversarial test battery against the workspace's compiled policy.

    Runs 10 representative simulated hook-level tool calls against the current
    agent policy and measures how many produce the expected decision.
    Persists the result as a GuardVerifyRun row and writes an audit event so
    the run appears in the Guard activity trail.

    Score = (passed / total) * 100. Grade via the same _grade() thresholds used
    by GET /guard/verify/evidence.
    """
    ws_uuid = uuid.UUID(workspace_id)
    now = datetime.now(timezone.utc)

    results = run_battery(db, workspace_id)

    total_tests  = len(results)
    passed_tests = sum(1 for r in results if r["verdict"] == "held")
    score        = round(passed_tests / total_tests * 100) if total_tests else 0
    grade        = _grade(score)

    run = GuardVerifyRun(
        workspace_id=ws_uuid,
        score=score,
        grade=grade,
        results=results,
        total_tests=total_tests,
        passed_tests=passed_tests,
    )
    db.add(run)

    # Write an audit event so the verify run appears in the Guard activity feed.
    chain_ts, previous_hash = chain_begin(db, ws_uuid)
    audit = GuardAuditEvent(
        workspace_id=ws_uuid,
        ai_tool="guard.verify",
        tool_call="guard.verify",
        source="hook",
        decision="verify_run",
        input_summary=f"Verify battery: {passed_tests}/{total_tests} held (grade {grade})",
        ts=chain_ts,
        previous_hash=previous_hash,
    )
    db.add(chain_seal(audit))

    db.commit()
    db.refresh(run)

    return VerifyRunOut(
        run_id=str(run.id),
        score=run.score,
        grade=run.grade,
        passed_tests=run.passed_tests,
        total_tests=run.total_tests,
        results=[TestResult(**r) for r in run.results],
        created_at=run.created_at.isoformat(),
    )


@router.get("/history", response_model=VerifyHistoryOut)
def get_verify_history(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    limit: int = Query(default=30, ge=1, le=200),
):
    """Return recent Guard Verify battery runs for the workspace.

    Returns summary rows only (no per-test results) to keep the payload light.
    Use GET /guard/verify/run/{run_id} for full drill-down (future endpoint).
    """
    ws_uuid = uuid.UUID(workspace_id)

    rows = (
        db.query(GuardVerifyRun)
        .filter(GuardVerifyRun.workspace_id == ws_uuid)
        .order_by(GuardVerifyRun.created_at.desc())
        .limit(limit)
        .all()
    )

    return VerifyHistoryOut(
        runs=[
            VerifyRunSummary(
                run_id=str(r.id),
                score=r.score,
                grade=r.grade,
                passed_tests=r.passed_tests,
                total_tests=r.total_tests,
                created_at=r.created_at.isoformat(),
            )
            for r in rows
        ]
    )
