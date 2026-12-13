"""Effective vs saved policy state and per-client sync state (#2687 slice 3).

``record_hook_sync`` runs when ``GET /guard/policies/sync`` serves a hook
client. It stores which effective policy the server handed to that client.
This is what the server *served*; the CLI does not acknowledge applying it.

``publish_state`` answers, per workspace: which version is enforced, whether
the saved policy has unpublished changes, and which clients were last served
an older policy.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.guard import policy_publish_constants as C
from app.modules.guard import policy_versions as versions
from app.modules.guard.models import GuardPolicySyncState, get_policy_hash

log = structlog.get_logger(__name__)

STATUS_CURRENT = "current"
STATUS_STALE = "stale"


def record_hook_sync(db: Session, workspace_id: uuid.UUID, token: str | None) -> None:
    """Remember the policy served to an agent-token hook client. Never raises.

    Only agent tokens minted for this workspace are recorded; other callers
    have no stable per-client identity (or belong to another workspace).
    """
    if not token or not token.startswith(C.MACHINE_TOKEN_PREFIXES):
        return
    try:
        from app.core.auth import _resolve_agent_token
        identity, _ = _resolve_agent_token(token, db)
        if identity is None or str(identity.workspace_id) != str(workspace_id):
            return
        latest = versions.latest_version(db, workspace_id)
        values = {
            "workspace_id": workspace_id,
            "client_key": f"agent:{identity.id}"[:128],
            "client_kind": C.CLIENT_KIND_HOOK,
            "label": (identity.name or "")[:255] or None,
            "agent_identity_id": str(identity.id),
            "policy_version": latest.version if latest else None,
            "policy_hash": get_policy_hash(db, workspace_id, "agent") or "",
            "synced_at": datetime.now(timezone.utc),
        }
        stmt = pg_insert(GuardPolicySyncState).values(id=uuid.uuid4(), **values).on_conflict_do_update(
            constraint="uq_guard_policy_sync_state_client",
            set_={k: values[k] for k in ("label", "policy_version", "policy_hash", "synced_at")},
        )
        db.execute(stmt)
        db.commit()
    except Exception as exc:  # noqa: BLE001 — sync must never fail on bookkeeping
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        log.warning("guard.policy.sync_state_failed", workspace_id=str(workspace_id),
                    error=type(exc).__name__)


def _client_status(row: GuardPolicySyncState, published_version: int | None, effective_hash: str) -> str:
    if published_version is not None:
        return STATUS_CURRENT if row.policy_version == published_version else STATUS_STALE
    return STATUS_CURRENT if row.policy_hash and row.policy_hash == effective_hash else STATUS_STALE


def _version_out(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "version": row.version,
        "source": row.source,
        "based_on_version": row.based_on_version,
        "rolled_back_from": row.rolled_back_from,
        "published_by": row.published_by,
        "published_by_email": row.published_by_email,
        "published_at": row.published_at,
        "note": row.note,
        "content_hash": row.content_hash,
        "diff_summary": row.diff_summary or {},
    }


def publish_state(db: Session, workspace_id: uuid.UUID) -> dict[str, Any]:
    """Published (effective) vs saved (draft) state plus per-client staleness."""
    from app.modules.guard.policy_engine import compute_policy

    latest = versions.latest_version(db, workspace_id)
    inputs = versions.draft_inputs(db, workspace_id)
    draft_hash = versions.content_hash(inputs)
    compute_policy(db, workspace_id, "agent")  # make sure the effective hash is cached
    effective_hash = get_policy_hash(db, workspace_id, "agent") or ""
    db.commit()
    published_version = latest.version if latest else None

    rows = (
        db.query(GuardPolicySyncState)
        .filter(GuardPolicySyncState.workspace_id == workspace_id)
        .order_by(GuardPolicySyncState.synced_at.desc())
        .limit(C.SYNC_CLIENTS_MAX)
        .populate_existing()
        .all()
    )
    owners = _owner_emails(db, workspace_id, rows)
    clients = [
        {
            "client_key": r.client_key,
            "client_kind": r.client_kind,
            "label": r.label,
            "owner_email": owners.get(str(r.agent_identity_id)) if r.agent_identity_id else None,
            "policy_version": r.policy_version,
            "policy_hash": r.policy_hash,
            "synced_at": r.synced_at,
            "status": _client_status(r, published_version, effective_hash),
        }
        for r in rows
    ]
    return {
        "mode": C.MODE_REVIEWED if latest else C.MODE_DIRECT,
        "published": _version_out(latest),
        "effective_policy_hash": effective_hash,
        "draft_hash": draft_hash,
        "base_version": published_version or 0,
        "draft_has_changes": bool(latest and latest.content_hash != draft_hash),
        "clients": clients,
        "stale_clients": sum(1 for c in clients if c["status"] == STATUS_STALE),
    }


def _owner_emails(db: Session, workspace_id: uuid.UUID, rows: list[GuardPolicySyncState]) -> dict[str, str]:
    """Email of the person each client's agent identity belongs to, for display.

    Auto-provisioned identities are named ``<sign-in user id> (auto)``, which
    means nothing to an admin. The owner is the identity's ``owner_user_id``,
    else ``created_by_clerk_user_id``, else the user id in that auto name. It
    resolves to the workspace user's email, else the email on that user's
    Guard sessions, else the sign-in provider (cached per process)."""
    ids = list({str(r.agent_identity_id) for r in rows if r.agent_identity_id})
    if not ids:
        return {}
    owner_by_id: dict[str, str] = {}
    emails: dict[str, str] = {}
    try:
        found = db.execute(
            text("""
                SELECT ai.id AS identity_id,
                       COALESCE(ai.owner_user_id, ai.created_by_clerk_user_id) AS owner,
                       COALESCE(
                         (SELECT u.email FROM users u
                           WHERE u.clerk_id = COALESCE(ai.owner_user_id, ai.created_by_clerk_user_id)
                           LIMIT 1),
                         (SELECT s.user_email FROM guard_sessions s
                           WHERE s.workspace_id = ai.workspace_id
                             AND s.clerk_user_id = COALESCE(ai.owner_user_id, ai.created_by_clerk_user_id)
                             AND s.user_email IS NOT NULL
                           ORDER BY s.started_at DESC NULLS LAST LIMIT 1)
                       ) AS email
                  FROM agent_identities ai
                 WHERE ai.workspace_id = :ws AND ai.id = ANY(:ids)
            """),
            {"ws": workspace_id, "ids": ids},
        ).fetchall()
        for r in found:
            if r.owner:
                owner_by_id[str(r.identity_id)] = r.owner
            if r.email:
                emails[str(r.identity_id)] = r.email
    except Exception as exc:  # noqa: BLE001 — display only; never fail the page
        db.rollback()
        log.warning("guard.policy.client_owner_lookup_failed", workspace_id=str(workspace_id),
                    error=type(exc).__name__)
    for r in rows:
        iid = str(r.agent_identity_id) if r.agent_identity_id else None
        if iid and iid not in owner_by_id and r.label:
            m = C.AUTO_IDENTITY_LABEL.match(r.label)
            if m:
                owner_by_id[iid] = m.group(1)
    from app.core.auth_clerk import get_clerk_user_email
    lookups = 0
    for iid, owner in owner_by_id.items():
        if iid in emails or lookups >= C.OWNER_PROVIDER_LOOKUPS_MAX:
            continue
        lookups += 1
        email = get_clerk_user_email(owner)
        if email:
            emails[iid] = email
    return emails


version_out = _version_out
