"""Verify the per-workspace usage hash chain (#2837). Additive to chain verification.

``guard_event_usage`` rows are chained by ``previous_usage_hash`` and bound to the sealed
event's ``entry_hash``. Breaks are reported under their own key and never change the
event-chain ``valid`` flag. Kinds: ``hash_mismatch`` (row edited), ``chain_link`` (a row was
deleted, reordered or inserted), ``event_mismatch`` (the sealed event no longer matches the
``event_entry_hash`` the usage was bound to). Deleting the newest row is not detectable.
"""
from __future__ import annotations

from uuid import UUID

from app.modules.guard.models import GuardAuditEvent, GuardEventUsage
from app.modules.guard.usage_fold import usage_record_hash

MAX_BREAK_DETAILS = 50


def verify_usage_chain(db, workspace_id) -> dict:
    workspace_id = UUID(str(workspace_id))
    # guard_event_usage has FORCE RLS. Callers may commit first (verify_audit_history does),
    # which drops the SET LOCAL workspace; without re-asserting it every row is hidden and
    # the usage chain reports a false valid with total 0.
    from app.core.workspace_context import set_workspace_rls
    set_workspace_rls(db, workspace_id)
    rows = (db.query(GuardEventUsage, GuardAuditEvent.entry_hash)
            .outerjoin(GuardAuditEvent, GuardAuditEvent.id == GuardEventUsage.event_id)
            .filter(GuardEventUsage.workspace_id == workspace_id)
            .order_by(GuardEventUsage.recorded_at, GuardEventUsage.id).yield_per(200))
    previous, total, breaks = None, 0, []

    def note(row, kind):
        breaks.append({"id": str(row.id), "event_id": str(row.event_id), "kind": kind,
                       "recorded_at": row.recorded_at.isoformat()})

    for row, event_hash in rows:
        total += 1
        if (row.previous_usage_hash or None) != previous:
            note(row, "chain_link")
        if usage_record_hash(row) != row.usage_hash:
            note(row, "hash_mismatch")
        if event_hash is not None and row.event_entry_hash != event_hash:
            note(row, "event_mismatch")
        previous = row.usage_hash  # follow the stored hash so one edit is one break, not a cascade
    return {"valid": not breaks, "total": total, "breaks": len(breaks), "break_details": breaks[:MAX_BREAK_DETAILS]}
