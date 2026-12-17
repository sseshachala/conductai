"""Block receipt endpoints (#1712 Track 1 quick win 2/3).

Every Guard block response carries `receipt_id` + `receipt_url` so an SDK
error message can jump straight to a Lens receipt page. Two read paths:

- ``GET /guard/blocks/{id}`` — workspace-authenticated. Any member with
  ``guard.activity.view_own`` can read blocks in their own workspace.
- ``GET /guard/blocks/public/{id}/{token}`` — no auth. The receipt row must
  have a ``share_token_hash`` (populated only for trial workspaces) that
  matches sha256(token), and the row's workspace must still be plan='trial'
  at read time (so a converted paid workspace can't leak old trial receipts).

Payload is a redacted subset of the audit row — enough to render the
receipt card + seed a Lens chat about the block, without exposing raw
prompts or PII to arbitrary link recipients.
"""
from __future__ import annotations

import uuid as _uuid

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard.audit_redaction import scrub_text
from app.guard.receipts import build_receipt_url, hash_share_token, mint_share_token

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/guard/blocks", tags=["guard-blocks"])


def _row_to_receipt(row) -> dict:
    """Redacted receipt payload. Keeps rule + decision + provider context
    but strips the raw prompt — the summary already lives in input_summary
    which is bounded to 200 chars and pre-redacted upstream."""
    return {
        "receipt_id": str(row.id),
        "ts": row.ts.isoformat() if row.ts else None,
        "decision": row.decision,
        "rule_id": row.rule_id,
        "rule_message": scrub_text(row.rule_message),
        "provider": row.provider,
        "model": row.model,
        "ai_tool": row.ai_tool,
        "input_summary": scrub_text(row.input_summary),
        "evaluated_rules": row.evaluated_rules,
        "defense_score": row.defense_score,
        "conductai_run_id": row.conductai_run_id,
        "hook_session_id": row.hook_session_id,
        "hostname": getattr(row, "hostname", None),
        "os_info": getattr(row, "os_info", None),
        "client_version": getattr(row, "client_version", None),
        "client_ip": getattr(row, "client_ip", None),
    }


def _fetch_blocked(db: Session, receipt_id: _uuid.UUID):
    return db.execute(
        text("""
            SELECT id, workspace_id, ts, decision, rule_id, rule_message,
                   provider, model, ai_tool, input_summary,
                   evaluated_rules, defense_score,
                   conductai_run_id, hook_session_id,
                   hostname, os_info, client_version, client_ip,
                   share_token_hash
            FROM guard_audit_events
            WHERE id = :id
              AND decision IN ('blocked', 'budget_exceeded', 'rate_limited')
            LIMIT 1
        """),
        {"id": str(receipt_id)},
    ).fetchone()


@router.get("/{receipt_id}")
def get_receipt(
    receipt_id: _uuid.UUID,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.activity.view_own")),
):
    """Workspace-scoped receipt read. Cross-workspace requests get 404."""
    row = _fetch_blocked(db, receipt_id)
    if row is None or str(row.workspace_id) != str(workspace_id):
        raise HTTPException(status_code=404, detail="receipt_not_found")
    return _row_to_receipt(row)


@router.get("/public/{receipt_id}/{token}")
def get_receipt_public(
    receipt_id: _uuid.UUID,
    token: str,
    db: Session = Depends(get_db),
):
    """Anonymous receipt read. Hash-check the token against the row and
    re-verify the workspace is still on the trial plan — a workspace that
    converted to paid must not leak old trial receipts through this route.

    The plan value is the ``TRIAL_PLAN`` constant (``free_trial``) — not the
    literal string ``"trial"``. Earlier revisions of this endpoint compared
    against the wrong string and 404'd every request (#1712 PR 5 bugfix)."""
    from app.modules.guard.trial_seed import TRIAL_PLAN
    row = _fetch_blocked(db, receipt_id)
    if row is None or not row.share_token_hash:
        raise HTTPException(status_code=404, detail="receipt_not_found")
    if row.share_token_hash != hash_share_token(token):
        raise HTTPException(status_code=404, detail="receipt_not_found")
    plan = db.execute(
        text("SELECT plan FROM workspaces WHERE id = :ws"),
        {"ws": str(row.workspace_id)},
    ).scalar()
    if plan != TRIAL_PLAN:
        raise HTTPException(status_code=404, detail="receipt_not_found")
    receipt = _row_to_receipt(row)
    # The public link can be pasted anywhere: never expose the caller's IP or hostname.
    for private in ("client_ip", "hostname"):
        receipt.pop(private, None)
    return receipt


class ShareOut(BaseModel):
    """Response for POST /guard/blocks/{id}/share.

    `receipt_url` is populated on a fresh share (raw token revealed once);
    `already_shared=True` means the row already had a hash and the raw
    token isn't recoverable — owner needs revoke+reshare (future PR) to
    get a new URL. Same Notion-style pattern as the FE ShareButton."""
    receipt_id: str
    already_shared: bool
    receipt_url: str | None


@router.post("/{receipt_id}/share", response_model=ShareOut)
def make_shareable(
    receipt_id: _uuid.UUID,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.activity.view_own")),
):
    """Owner-triggered share: mint a share token for this receipt so the
    owner can paste a public URL into Slack/email/tweet. Cross-workspace
    requests 404. Idempotent on the "already shareable" branch —
    re-clicking returns the same URL, but the raw token is only revealed
    once (subsequent calls return the public URL with an opaque marker so
    the owner can copy the link but not the raw token, matching Notion's
    "you can view this link but not re-copy the secret" pattern)."""
    row = _fetch_blocked(db, receipt_id)
    if row is None or str(row.workspace_id) != str(workspace_id):
        raise HTTPException(status_code=404, detail="receipt_not_found")

    if row.share_token_hash:
        # Already shared. We don't have the raw token anymore (hash only).
        # Return already-shared so the FE can say "This link is public"
        # without hinting the token can be reconstructed. Owner who lost
        # the URL needs revoke + re-share (future PR).
        return ShareOut(
            receipt_id=str(row.id),
            already_shared=True,
            receipt_url=None,
        )

    raw, digest = mint_share_token()
    db.execute(
        text("""
            UPDATE guard_audit_events
            SET share_token_hash = :hash
            WHERE id = :id AND workspace_id = :ws
        """),
        {"hash": digest, "id": str(receipt_id), "ws": str(workspace_id)},
    )
    db.commit()
    log.info(
        "guard.blocks.shared",
        receipt_id=str(receipt_id), workspace_id=workspace_id,
    )
    return ShareOut(
        receipt_id=str(row.id),
        already_shared=False,
        receipt_url=build_receipt_url(str(row.id), raw),
    )
