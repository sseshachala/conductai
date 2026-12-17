"""Bounded prefix archival; preserve online receipt/accounting facts."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import sqlalchemy as sa
import structlog

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.workspace_context import set_workspace_rls
from app.models.workspace import Workspace
from app.modules.guard.audit_archive import (
    ArchiveIntegrityError, S3ArchiveStore, archive_keys, canonical, digest,
    persist_archive, read_verified_archive, verify_manifest,
)
from app.modules.guard.audit_chain import ChainBroken, ChainWalker
from app.modules.guard.audit_chain import HASHED_FIELDS
from app.modules.guard.audit_chain_report import ChainCollector
from app.modules.guard.audit_signing import verify_latest_checkpoint
from app.modules.guard.models import (
    BudgetReservation, GuardAuditArchiveSegment, GuardAuditEvent, GuardAuditRetentionHold,
)

log = structlog.get_logger(__name__)
# Keep every field used by receipts, accounting, reconciliation and attribution.
# Only raw content is removed after its encrypted archive has been verified.
PAYLOAD_FIELDS = ("input_summary", "result_summary", "blast_radius")
# Request-origin personal data (host, OS, device, IP) is cleared with the payload once the
# verified archive holds the full row. client_version is not personal and stays.
ORIGIN_PERSONAL_FIELDS = ("hostname", "os_info", "device_id", "client_ip")


def _snapshot(row) -> dict:
    return {column.name: getattr(row, column.name) for column in GuardAuditEvent.__table__.columns}


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def checkpoint_anchor(db, workspace_id, settings_obj=settings, *, summary=None) -> tuple[str, str, int]:
    segments = (db.query(GuardAuditArchiveSegment)
                .filter(GuardAuditArchiveSegment.workspace_id == workspace_id)
                .order_by(GuardAuditArchiveSegment.ordinal).all())
    previous_manifest, previous_entry, ordinal = "", "", 0
    if segments:
        signing, _ = archive_keys(settings_obj)
    for segment in segments:
        manifest = segment.manifest
        verify_manifest(manifest, segment.signature, signing, workspace_id=str(workspace_id),
                        previous_hash=previous_manifest)
        if digest(canonical(manifest)) != segment.manifest_hash or segment.ordinal != ordinal + 1:
            raise ArchiveIntegrityError("Archive checkpoint ordering/hash mismatch")
        if manifest["ordinal"] != segment.ordinal:
            raise ArchiveIntegrityError("Archive checkpoint ordinal mismatch")
        if manifest["first_previous_hash"] is not None:
            if manifest["first_previous_hash"] != previous_entry:
                raise ArchiveIntegrityError("Archive audit boundary is broken")
            previous_entry = manifest["last_entry_hash"]
        count = (db.query(GuardAuditEvent.id).filter(
            GuardAuditEvent.workspace_id == workspace_id,
            GuardAuditEvent.archive_segment_id == segment.id,
            GuardAuditEvent.id.in_([UUID(value) for value in manifest["event_ids"]]),
        ).count())
        if count != manifest["event_count"]:
            raise ArchiveIntegrityError("Archived receipt/accounting references are missing")
        if summary is not None:
            summary["total"] += count
            summary["first_ts"] = summary["first_ts"] or manifest["first_ts"]
            summary["last_ts"] = manifest["last_ts"]
        previous_manifest, ordinal = segment.manifest_hash, segment.ordinal
    return previous_manifest, previous_entry, ordinal


def _eligible_prefix(db, workspace_id, cutoff, limit, *, now, for_update=False):
    query = (db.query(GuardAuditEvent).filter(
        GuardAuditEvent.workspace_id == workspace_id,
        GuardAuditEvent.archive_segment_id.is_(None),
    ).order_by(GuardAuditEvent.ts, GuardAuditEvent.id).limit(limit))
    if for_update:
        query = query.with_for_update()
    rows = query.all()
    holds = db.query(GuardAuditRetentionHold).filter(
        GuardAuditRetentionHold.workspace_id == workspace_id,
        GuardAuditRetentionHold.active.is_(True),
    ).all()
    request_ids = [row.request_id for row in rows if row.request_id]
    open_requests = {row.request_id for row in db.query(BudgetReservation.request_id).filter(
        BudgetReservation.workspace_id == workspace_id,
        BudgetReservation.request_id.in_(request_ids), BudgetReservation.status == "open",
    ).all()} if request_ids else set()
    selected = []
    blocked = None
    for row in rows:
        if _utc(row.ts) >= cutoff:
            break
        if any(_utc(hold.starts_at) <= _utc(row.ts) and
               (hold.ends_at is None or _utc(row.ts) <= _utc(hold.ends_at)) for hold in holds):
            blocked = "legal_hold"
            break
        if row.lifecycle_state not in (None, "finalized", "orphaned", "expired") or row.decision in ("approval_pending", "approval"):
            blocked = "incomplete"
            break
        if row.lease_expires_at is not None and _utc(row.lease_expires_at) > now:
            blocked = "incomplete"
            break
        if row.request_id in open_requests:
            blocked = "open_reservation"
            break
        selected.append(row)
    return selected, blocked


def verify_event_rows(rows, previous_hash="", *, walker: ChainWalker | None = None) -> str:
    """Verify ``rows`` in chain order; pre-#2518 forks pass and are listed on ``walker``."""
    walker = walker or ChainWalker(previous_hash)
    for row in rows:
        try:
            walker.feed(row)
        except ChainBroken as exc:
            raise ArchiveIntegrityError("Audit source chain is broken") from exc
    return walker.previous


def _validate_retention_policy(settings_obj):
    days = settings_obj.guard_audit_retention_days
    if days is None:
        raise ValueError("Configure GUARD_AUDIT_RETENTION_DAYS before enabling audit retention")
    if days < settings_obj.guard_projection_retention_days:
        raise ValueError("Audit retention must not be shorter than search projection retention")


def archive_workspace_once(workspace_id, *, session_factory=SessionLocal, settings_obj=settings,
                           store=None, now=None, dry_run=None) -> dict:
    now = _utc(now or datetime.now(timezone.utc))
    workspace_id = UUID(str(workspace_id))
    dry_run = settings_obj.guard_audit_retention_dry_run if dry_run is None else dry_run
    result = {"dry_run": dry_run, "candidates": 0, "archived": 0, "blocked_reason": None}
    days = settings_obj.guard_audit_retention_days
    if days is None:
        return {**result, "blocked_reason": "unconfigured"}
    _validate_retention_policy(settings_obj)
    cutoff = now - timedelta(days=days)
    limit = settings_obj.guard_audit_retention_batch_size
    with session_factory() as db:
        set_workspace_rls(db, workspace_id)
        previous_manifest, previous_entry, ordinal = checkpoint_anchor(db, workspace_id, settings_obj)
        rows, blocked = _eligible_prefix(db, workspace_id, cutoff, limit, now=now)
        snapshot = json.loads(canonical([_snapshot(row) for row in rows]))
    # No database connection is held during upload/read-back/provider failures.
    result.update(candidates=len(snapshot), blocked_reason=blocked)
    if not snapshot:
        return result
    verify_event_rows(snapshot, previous_entry)
    if dry_run:
        return result
    if not settings_obj.guard_audit_retention_enabled:
        return {**result, "blocked_reason": "disabled"}
    store = store or S3ArchiveStore(settings_obj)
    manifest, signature = persist_archive(snapshot, previous_manifest, ordinal + 1, settings_obj, store)
    read_verified_archive(manifest, signature, settings_obj, store, workspace_id=str(workspace_id))
    with session_factory() as db:
        set_workspace_rls(db, workspace_id)
        # Hold creation/release uses the same workspace lock. New holds and
        # source changes during storage I/O must stop compaction, not race it.
        db.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
        db.query(Workspace.id).filter(Workspace.id == workspace_id).with_for_update().one()
        current_manifest, current_entry, current_ordinal = checkpoint_anchor(db, workspace_id, settings_obj)
        if (current_manifest, current_entry, current_ordinal) != (previous_manifest, previous_entry, ordinal):
            return {**result, "blocked_reason": "checkpoint_changed"}
        rows, blocked = _eligible_prefix(db, workspace_id, cutoff, len(snapshot), now=now, for_update=True)
        if canonical([_snapshot(row) for row in rows]) != canonical(snapshot):
            return {**result, "blocked_reason": blocked or "source_changed"}
        segment = GuardAuditArchiveSegment(
            id=uuid4(), workspace_id=workspace_id, ordinal=ordinal + 1, manifest=manifest,
            manifest_hash=digest(canonical(manifest)), signature=signature, archived_at=now,
        )
        db.add(segment)
        db.flush()
        for row in rows:
            for field in (*PAYLOAD_FIELDS, *ORIGIN_PERSONAL_FIELDS):
                setattr(row, field, None)
            row.archive_segment_id = segment.id
        db.commit()
    result["archived"] = len(snapshot)
    return result


def run_audit_retention_once(*, session_factory=SessionLocal, settings_obj=settings, store=None, now=None) -> dict:
    aggregate = {"workspaces": 0, "candidates": 0, "archived": 0, "errors": 0,
                 "dry_run": settings_obj.guard_audit_retention_dry_run}
    if not settings_obj.guard_audit_retention_enabled:
        return aggregate
    _validate_retention_policy(settings_obj)
    if not aggregate["dry_run"]:
        archive_keys(settings_obj)
        store = store or S3ArchiveStore(settings_obj)
    # Workspace paging bounds each scheduling pass and all owned transactions.
    cursor = None
    while True:
        with session_factory() as db:
            query = db.query(Workspace.id).order_by(Workspace.id)
            if cursor:
                query = query.filter(Workspace.id > cursor)
            ids = [row.id for row in query.limit(100).all()]
        if not ids:
            break
        for workspace_id in ids:
            try:
                result = archive_workspace_once(workspace_id, session_factory=session_factory,
                    settings_obj=settings_obj, store=store, now=now)
                aggregate["workspaces"] += 1
                for name in ("candidates", "archived"):
                    aggregate[name] += result[name]
                from app.modules.guard.observability.metrics import GUARD_AUDIT_RETENTION_EVENTS
                GUARD_AUDIT_RETENTION_EVENTS.labels(outcome=result["blocked_reason"] or "success",
                    dry_run=str(result["dry_run"]).lower()).inc(result["archived"] or result["candidates"])
            except Exception as exc:
                aggregate["errors"] += 1
                # Storage exceptions may contain endpoints/credentials. Log type only.
                log.error("guard.audit_retention.failed", error_type=type(exc).__name__)
        cursor = ids[-1]
    log.info("guard.audit_retention.completed", **aggregate)
    return aggregate


KNOWN_RACE_DETAIL_LIMIT = 50
WALK_BATCH = 2000


def _complete_from(db, workspace_id):
    """Derived coverage window start; never lets a lookup failure fail verification."""
    from app.modules.guard.audit_export import chain_complete_from
    try:
        return chain_complete_from(db, workspace_id)
    except Exception:  # noqa: BLE001
        log.warning("guard.audit.chain_complete_from_failed")
        return None


def _evidence_coverage(db, workspace_id, chained_total: int) -> dict:
    """Say how much of the retained history the chain actually covers (#2688).

    ``valid`` only means "no chained row failed". An empty workspace, or rows that
    carry no chain fields (written before chaining), are missing evidence, not a
    pass: ``evidence`` is ``none`` | ``partial`` | ``chained``. Rows still in flight
    (accepted, sealed at finalize) are counted separately and are not a gap.
    """
    from sqlalchemy import func

    try:
        base = db.query(func.count(GuardAuditEvent.id)).filter(
            GuardAuditEvent.workspace_id == workspace_id, GuardAuditEvent.archive_segment_id.is_(None),
            GuardAuditEvent.entry_hash.is_(None))
        in_flight = base.filter(GuardAuditEvent.lifecycle_state == "accepted").scalar() or 0
        unchained = (base.scalar() or 0) - in_flight
    except Exception:  # noqa: BLE001 - coverage is advisory; never fail verification over it
        log.warning("guard.audit.evidence_coverage_failed")
        return {"evidence": "unknown", "unchained_rows": None, "in_flight_rows": None}
    evidence = "none" if chained_total == 0 and unchained == 0 else "partial" if unchained else "chained"
    return {"evidence": evidence, "unchained_rows": unchained, "in_flight_rows": in_flight}


def _report_fields(collector: ChainCollector) -> dict:
    segments = collector.finish()
    return {
        "breaks": collector.breaks, "breaks_total": collector.break_total,
        "breaks_omitted": collector.break_total - len(collector.breaks),
        "break_kinds": dict(collector.kind_counts),
        "explained_breaks": collector.explained_breaks, "unexplained_breaks": collector.unexplained_breaks,
        "segments": segments, "segments_total": collector.segments_total,
        "segments_omitted": collector.segments_total - len(segments),
        "verified_rows": collector.verified_rows,
        "verified_continuously_since": collector.verified_continuously_since,
    }


def _checkpoint_start(db, workspace_id, checkpoint) -> tuple[str | None, object | None, str]:
    """(head_entry_hash, head row, reason) to start from; head is None when it cannot be used."""
    if checkpoint["status"] == "none":
        return None, None, ("no signed checkpoint exists: the worker writes them only when "
                            "GUARD_AUDIT_CHECKPOINT_BACKEND is kms or local (docs/reference/audit-checkpoints.md)")
    if checkpoint["status"] != "valid":
        return None, None, f"latest checkpoint is {checkpoint['status']}"
    from app.modules.guard.audit_signing import latest_checkpoint

    head_hash = (latest_checkpoint(db, workspace_id) or {}).get("head_entry_hash")
    head = db.query(GuardAuditEvent).filter(
        GuardAuditEvent.workspace_id == workspace_id, GuardAuditEvent.entry_hash == head_hash,
        GuardAuditEvent.archive_segment_id.is_(None)).first() if head_hash else None
    return head_hash, head, "" if head is not None else "checkpoint head row is not in the retained chain"


def verify_audit_history(db, workspace_id, *, settings_obj=settings, from_checkpoint=False) -> dict:
    """Walk the whole retained chain and report every break (#2839).

    ``valid`` is False when any break exists (explained or not) or the signed checkpoint
    fails; pre-#2518 append-race forks (every entry_hash correct) are reported under
    ``known_append_races`` and do not invalidate the chain. ``unexplained_breaks`` and
    ``explained_breaks`` separate known post-seal mutations from everything else, and
    ``segments`` / ``verified_continuously_since`` say which rows verified. With
    ``from_checkpoint`` the walk starts after the latest valid signed checkpoint head, so an
    older break cannot mask later segments; ``checkpoint_anchor`` says whether that was used.
    Nothing here rewrites or repairs a stored row.
    """
    workspace_id = UUID(str(workspace_id))
    first_ts = last_ts = broken_at = None
    count = 0
    summary = {"total": 0, "first_ts": None, "last_ts": None}
    collector = ChainCollector()
    anchor = {"requested": bool(from_checkpoint), "used": False}

    def races() -> dict:
        found = collector.known_append_races
        return {"known_append_races": len(found), "known_append_race_details": found[:KNOWN_RACE_DETAIL_LIMIT],
                "chain_complete_from": _complete_from(db, workspace_id), "checkpoint_anchor": anchor,
                **_evidence_coverage(db, workspace_id, count), **_report_fields(collector)}

    try:
        _, collector.previous, _ = checkpoint_anchor(db, workspace_id, settings_obj, summary=summary)
        count, first_ts, last_ts = summary["total"], summary["first_ts"], summary["last_ts"]
        checkpoint = verify_latest_checkpoint(db, workspace_id)
        columns = [GuardAuditEvent.__table__.c[name] for name in (*HASHED_FIELDS, "entry_hash")]
        query = sa.select(*columns).where(
            GuardAuditEvent.workspace_id == workspace_id, GuardAuditEvent.archive_segment_id.is_(None))
        if from_checkpoint:
            head_hash, head, reason = _checkpoint_start(db, workspace_id, checkpoint)
            if head is None:
                anchor["reason"] = reason
            else:
                anchor.update(used=True, checkpoint_ts=checkpoint["ts"], row_count=checkpoint["row_count"],
                              head_entry_hash=head_hash)
                collector.previous = head_hash
                count, first_ts = 0, None  # rows up to the head are covered by the signature, not re-walked
                query = query.filter(sa.tuple_(GuardAuditEvent.ts, GuardAuditEvent.id) > (head.ts, head.id))
        # Only the hashed columns, as plain tuples: no ORM entities for a 100k-row walk.
        stream = db.execute(query.order_by(GuardAuditEvent.ts, GuardAuditEvent.id),
                            execution_options={"yield_per": WALK_BATCH})
        for values in stream:
            row = values._asdict()
            count += 1
            first_ts = first_ts or row["ts"].isoformat()
            last_ts = row["ts"].isoformat()
            collector.feed(row)
        collector.finish()
        broken_at = collector.first_break_ts
        if checkpoint["status"] not in ("none", "valid"):
            return {"valid": False, "total": count, "verified_from": first_ts,
                    "broken_at": broken_at or "checkpoint_" + checkpoint["status"], "last_event": last_ts,
                    "checkpoint": checkpoint, **races()}
        return {"valid": collector.break_total == 0, "total": count, "verified_from": first_ts,
                "broken_at": broken_at, "last_event": last_ts, "checkpoint": checkpoint, **races()}
    except (ArchiveIntegrityError, KeyError, ValueError):
        return {"valid": False, "total": count, "verified_from": first_ts,
                "broken_at": broken_at or "archive_checkpoint", "last_event": last_ts, **races()}
