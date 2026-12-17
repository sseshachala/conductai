"""Append-only usage for sealed audit events (#2837): write and read sides.

Write: ``record_usage`` inserts one ``guard_event_usage`` row per event and never
touches the sealed ``guard_audit_events`` row (its hashed columns stay as sealed).

Read: usage is folded onto the event so readers see one logical event.
- SQL aggregates use ``FoldedEvent`` (ORM) or ``FOLDED_EVENTS_SQL`` (raw SQL): the
  events table LEFT JOINed to its single usage row, usage columns taking
  precedence. One row per event, so counts and cost sums never double count.
- Row readers call ``attach_usage`` and ``fold_value`` (batch lookup, no N+1).
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.modules.guard.audit_chain import canonical_record
from app.modules.guard.models import GuardAuditEvent, GuardEventUsage

log = structlog.get_logger("app.modules.guard.usage_fold")

# Columns that belong to the usage record. All are hashed columns of the sealed event.
USAGE_FIELDS = (
    "tokens_before", "tokens_after", "tokens_saved", "cost_usd_before", "cost_usd_after",
    "duration_ms", "execution_status", "result_summary", "blast_radius",
    "usage_source", "usage_status",
)
USAGE_HASH_VERSION = 1


def compute_usage_hash(event_id: Any, event_entry_hash: str | None, values: Mapping[str, Any]) -> str:
    """sha256 over the canonical usage record bound to the sealed event's entry_hash."""
    record = {k: v for k, v in canonical_record(values, 3).items() if k in USAGE_FIELDS}
    record["event_id"] = str(event_id)
    record["event_entry_hash"] = event_entry_hash or ""
    body = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(f"usage:v{USAGE_HASH_VERSION}:{body}".encode("utf-8")).hexdigest()


def record_usage(db, event: GuardAuditEvent, values: Mapping[str, Any]) -> bool:
    """Append the usage record for ``event``. Returns False when one already exists (idempotent)."""
    row = {k: values.get(k) for k in USAGE_FIELDS}
    stmt = pg_insert(GuardEventUsage.__table__).values(
        id=uuid.uuid4(), workspace_id=event.workspace_id, event_id=event.id,
        event_entry_hash=event.entry_hash, recorded_at=datetime.now(timezone.utc),
        usage_hash=compute_usage_hash(event.id, event.entry_hash, row), **row,
    ).on_conflict_do_nothing(constraint="uq_guard_event_usage_event_id")
    inserted = (db.execute(stmt).rowcount or 0) == 1
    if not inserted:
        log.info("guard.events.usage_already_recorded", event_id=str(event.id))
    return inserted


def _folded_subquery():
    ev, us = GuardAuditEvent.__table__, GuardEventUsage.__table__
    cols = [func.coalesce(us.c[c.name], c).label(c.name) if c.name in USAGE_FIELDS else c for c in ev.c]
    return select(*cols).select_from(ev.outerjoin(us, us.c.event_id == ev.c.id)).subquery("guard_audit_events_folded")


# ORM aggregate entity: same attribute names as GuardAuditEvent, usage folded in. Use it for
# column/aggregate queries only (not to load entities: identity-map instances would be stale).
# adapt_on_names: the folded usage columns are COALESCE expressions, which do not correspond to the
# table columns, so attributes must be matched to the subquery by name.
FoldedEvent = aliased(GuardAuditEvent, _folded_subquery(), adapt_on_names=True)


def folded_budget_eligible():
    """``GuardAuditEvent.budget_eligible()`` for ``FoldedEvent`` (client estimates never count)."""
    return FoldedEvent.tool_call.is_distinct_from("session_usage")


def _folded_columns() -> str:
    parts = []
    for c in GuardAuditEvent.__table__.c:
        parts.append(f"COALESCE(u.{c.name}, e.{c.name}) AS {c.name}" if c.name in USAGE_FIELDS else f"e.{c.name}")
    return ", ".join(parts)


# Raw-SQL equivalent: ``FROM {FOLDED_EVENTS_SQL} ae`` replaces ``FROM guard_audit_events ae``.
FOLDED_EVENTS_SQL = (
    f"(SELECT {_folded_columns()} FROM guard_audit_events e "
    "LEFT JOIN guard_event_usage u ON u.event_id = e.id)"
)


def attach_usage(db, events: Iterable[GuardAuditEvent]) -> None:
    """Batch-load usage rows for ``events`` and stash them on each instance (``_usage``)."""
    events = [e for e in events if e is not None]
    if not events:
        return
    ids = [e.id for e in events]
    rows = db.query(GuardEventUsage).filter(GuardEventUsage.event_id.in_(ids)).all()
    by_event = {r.event_id: r for r in rows}
    for e in events:
        e._usage = by_event.get(e.id)


def fold_value(event: GuardAuditEvent, name: str):
    """Event column ``name`` with the attached usage record (if any) taking precedence."""
    usage = vars(event).get("_usage")
    if usage is not None and name in USAGE_FIELDS:
        value = getattr(usage, name)
        if value is not None:
            return value
    return getattr(event, name, None)
