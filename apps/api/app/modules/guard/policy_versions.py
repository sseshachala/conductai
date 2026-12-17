"""Reviewed Guard policy versions: publish, rollback, diff and state (#2687 slice 3).

Model
-----
* The live tables (installed packs, custom rules, overrides) are the *saved*
  policy. Every existing edit path keeps writing them.
* ``publish`` freezes those inputs into an immutable ``GuardPolicyVersion``
  row (N+1). ``compute_policy`` then serves rules built only from the latest
  version, so later edits stay an unpublished draft until the next publish.
* ``rollback`` is a new version (N+1) that copies an older snapshot. History
  stays linear and every change of the effective policy has its own number.
* The effective policy hash (``guard_policy_cache.version_hash``) is prefixed
  with ``v<N>-``. Approvals are bound to that hash (slice 1), so an approval
  granted under an older version is never honored after a publish or rollback.
* A workspace without any version is in *direct* mode: edits apply at once
  (the behavior before this slice). Publishing the first version switches it
  to *reviewed* mode.

Publish and rollback take a per-workspace advisory lock, require the caller's
``base_version`` to be the current one, and (publish) the hash of the draft
the caller reviewed. Anything else is a 409 so the caller re-reviews the
actual diff.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.pii import redact_secrets
from app.modules.guard import policy_publish_constants as C
from app.modules.guard.models import (
    GuardAuditEvent,
    GuardPolicyCache,
    GuardPolicyVersion,
    chain_begin,
    chain_seal,
)

log = structlog.get_logger(__name__)


class PublishConflict(Exception):
    """The publish/rollback request no longer matches the current state."""

    def __init__(self, code: str, current_version: int, message: str):
        super().__init__(message)
        self.code = code
        self.current_version = current_version
        self.message = message


class VersionNotFound(Exception):
    """No such version in this workspace."""


@dataclass(frozen=True)
class Actor:
    user_id: str
    email: str | None = None


# ── Reads ─────────────────────────────────────────────────────────────────────

def latest_version(db: Session, workspace_id: uuid.UUID) -> GuardPolicyVersion | None:
    """The published version the evaluator enforces, or None in direct mode."""
    return (
        db.query(GuardPolicyVersion)
        .filter(GuardPolicyVersion.workspace_id == workspace_id)
        .order_by(GuardPolicyVersion.version.desc())
        .first()
    )


def get_version(db: Session, workspace_id: uuid.UUID, version: int) -> GuardPolicyVersion:
    row = (
        db.query(GuardPolicyVersion)
        .filter(GuardPolicyVersion.workspace_id == workspace_id, GuardPolicyVersion.version == version)
        .first()
    )
    if row is None:
        raise VersionNotFound(version)
    return row


def list_versions(db: Session, workspace_id: uuid.UUID, limit: int) -> list[GuardPolicyVersion]:
    return (
        db.query(GuardPolicyVersion)
        .filter(GuardPolicyVersion.workspace_id == workspace_id)
        .order_by(GuardPolicyVersion.version.desc())
        .limit(max(1, min(limit, C.VERSIONS_PAGE_MAX)))
        .all()
    )


def hash_prefix(version: int) -> str:
    return f"v{version}-"


def content_hash(inputs: dict[str, Any]) -> str:
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(f"{C.CONTENT_HASH_DOMAIN}\n{canonical}".encode()).hexdigest()


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    ts = datetime.fromisoformat(value) if isinstance(value, str) else value
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def cache_matches(cached: GuardPolicyCache, published: GuardPolicyVersion) -> bool:
    """Whether a cache row was built from ``published`` and no exception in it expired since."""
    if not cached.version_hash.startswith(hash_prefix(published.version)):
        return False
    computed = _parse_ts(cached.computed_at)
    now = datetime.now(timezone.utc)
    for override in (published.snapshot or {}).get("overrides") or []:
        expires = _parse_ts(override.get("expires_at"))
        if expires and computed and computed < expires <= now:
            return False
    return True


def draft_inputs(db: Session, workspace_id: uuid.UUID) -> dict[str, Any]:
    from app.modules.guard.policy_engine import collect_inputs
    return collect_inputs(db, workspace_id)


# ── Diff ──────────────────────────────────────────────────────────────────────

def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raw = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    clean, _ = redact_secrets(raw)
    return clean[: C.DIFF_VALUE_MAX]


def persona_view(inputs: dict[str, Any], persona: str, now: datetime) -> list[dict[str, Any]]:
    """Effective rules one diff column shows.

    The gateway enforces the ``proxy`` persona, and custom gateway rules are
    stored under it (POST /guard/policies with prompt/response gates). The
    ``gateway`` column therefore shows proxy rules too, so a reviewer sees every
    rule the gateway will enforce; on an id collision the gateway entry wins.
    """
    from app.modules.guard.policy_engine import build_from_inputs

    rules = build_from_inputs(inputs, persona, now)
    if persona != "gateway":
        return rules
    merged = {r.get("id"): r for r in build_from_inputs(inputs, C.GATEWAY_EVAL_PERSONA, now)}
    merged.update({r.get("id"): r for r in rules})
    return [merged[rid] for rid in sorted(merged, key=str)]


def diff_inputs(old: dict[str, Any] | None, new: dict[str, Any], *, include_values: bool) -> dict[str, Any]:
    """Rule-level diff of the effective rules two input sets produce.

    ``include_values`` adds redacted before/after values for the live draft
    diff. Stored summaries and audit rows keep rule ids and field names only.
    """
    if old is None:
        return {"initial": True, "added": [], "removed": [], "changed": [], "packs": [],
                "counts": {"added": 0, "removed": 0, "changed": 0}}
    now = datetime.now(timezone.utc)
    merged: dict[tuple, dict[str, Any]] = {}
    for persona in C.DIFF_PERSONAS:
        before = {r.get("id"): r for r in persona_view(old, persona, now)}
        after = {r.get("id"): r for r in persona_view(new, persona, now)}
        entries: list[tuple[str, str, dict[str, Any]]] = []
        for rid in sorted(after.keys() - before.keys(), key=str):
            entries.append(("added", rid, {"action": after[rid].get("action")}))
        for rid in sorted(before.keys() - after.keys(), key=str):
            entries.append(("removed", rid, {"action": before[rid].get("action")}))
        for rid in sorted(before.keys() & after.keys(), key=str):
            fields = [f for f in C.DIFF_FIELDS if before[rid].get(f) != after[rid].get(f)]
            if not fields:
                continue
            extra: dict[str, Any] = {"fields": fields}
            if include_values:
                extra["before"] = {f: _safe_value(before[rid].get(f)) for f in fields}
                extra["after"] = {f: _safe_value(after[rid].get(f)) for f in fields}
            entries.append(("changed", rid, extra))
        for kind, rid, extra in entries:
            key = (kind, rid, tuple(extra.get("fields") or ()))
            slot = merged.setdefault(key, {"rule_id": rid, "personas": [], **extra})
            slot["personas"].append(persona)
    out: dict[str, Any] = {"initial": False, "added": [], "removed": [], "changed": []}
    for (kind, _rid, _fields), entry in merged.items():
        out[kind].append(entry)
    old_packs = {p["slug"]: p.get("version") for p in old.get("packs") or []}
    new_packs = {p["slug"]: p.get("version") for p in new.get("packs") or []}
    out["packs"] = [
        {"slug": slug, "from": old_packs.get(slug), "to": new_packs.get(slug)}
        for slug in sorted(old_packs.keys() | new_packs.keys())
        if old_packs.get(slug) != new_packs.get(slug)
    ]
    out["counts"] = {k: len(out[k]) for k in ("added", "removed", "changed")}
    return out


# ── Writes ────────────────────────────────────────────────────────────────────

def _lock(db: Session, workspace_id: uuid.UUID) -> None:
    """Serialize publish/rollback for one workspace until the transaction ends."""
    if db.get_bind().dialect.name != "postgresql":
        return
    key = int.from_bytes(
        hashlib.sha256(f"guard_policy_publish:{workspace_id}".encode()).digest()[:8], "big", signed=True,
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


def _clean_note(note: str | None) -> str | None:
    if not note or not note.strip():
        return None
    clean, _ = redact_secrets(note.strip())
    return clean[: C.NOTE_MAX]


def _check_base(latest: GuardPolicyVersion | None, base_version: int) -> int:
    current = latest.version if latest else 0
    if base_version != current:
        raise PublishConflict(
            C.CONFLICT_STALE_BASE, current,
            f"The published version is now {current}, not {base_version}. Review the current diff again.",
        )
    return current


def _audit(db: Session, workspace_id: uuid.UUID, event: str, actor: Actor, row: GuardPolicyVersion) -> None:
    """Audit row in the same transaction as the version: both commit or neither."""
    counts = (row.diff_summary or {}).get("counts") or {}
    summary = (
        f"version={row.version} source={row.source} based_on={row.based_on_version} "
        f"rolled_back_from={row.rolled_back_from} added={counts.get('added', 0)} "
        f"removed={counts.get('removed', 0)} changed={counts.get('changed', 0)} "
        f"content_hash={row.content_hash[:16]}"
    )
    ts, prev = chain_begin(db, workspace_id)
    db.add(chain_seal(GuardAuditEvent(
        workspace_id=workspace_id,
        clerk_user_id=actor.user_id,
        user_email=actor.email,
        ai_tool="platform",
        tool_call=event,
        decision="allowed",
        rule_id=C.AUDIT_RULE_ID,
        input_summary=summary[:500],
        ts=ts,
        previous_hash=prev,
    )))


def _insert(db: Session, workspace_id: uuid.UUID, *, number: int, snapshot: dict[str, Any], digest: str,
            source: str, based_on: int | None, rolled_back_from: int | None, summary: dict[str, Any],
            note: str | None, actor: Actor, event: str) -> GuardPolicyVersion:
    row = GuardPolicyVersion(
        workspace_id=workspace_id, version=number, snapshot=snapshot, content_hash=digest,
        source=source, based_on_version=based_on, rolled_back_from=rolled_back_from,
        diff_summary=summary, note=_clean_note(note), published_by=actor.user_id,
        published_by_email=actor.email, published_at=datetime.now(timezone.utc),
    )
    db.add(row)
    try:
        db.flush()
        _audit(db, workspace_id, event, actor, row)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PublishConflict(C.CONFLICT_CONCURRENT, number - 1,
                              "Another publish finished first. Review the current diff again.") from exc
    except Exception:
        db.rollback()
        raise
    _activate(db, workspace_id)
    log.info("guard.policy.version_created", workspace_id=str(workspace_id), version=number,
             source=source, based_on=based_on, rolled_back_from=rolled_back_from,
             added=summary.get("counts", {}).get("added", 0),
             removed=summary.get("counts", {}).get("removed", 0),
             changed=summary.get("counts", {}).get("changed", 0))
    return row


def _activate(db: Session, workspace_id: uuid.UUID) -> None:
    """Drop every cached copy of the old policy and warm the new one."""
    from app.modules.guard.policy_engine import compute_policy, invalidate_policy_cache
    invalidate_policy_cache(db, workspace_id)
    try:
        for persona in C.WARM_PERSONAS:
            compute_policy(db, workspace_id, persona)
        db.commit()
    except Exception as exc:  # noqa: BLE001 — the next read rebuilds the cache
        db.rollback()
        log.warning("guard.policy.warm_failed", workspace_id=str(workspace_id), error=type(exc).__name__)


def publish(db: Session, workspace_id: uuid.UUID, *, actor: Actor, base_version: int, draft_hash: str,
            note: str | None = None) -> GuardPolicyVersion:
    """Freeze the reviewed draft as version N+1 and make it the enforced policy."""
    _lock(db, workspace_id)
    latest = latest_version(db, workspace_id)
    current = _check_base(latest, base_version)
    inputs = draft_inputs(db, workspace_id)
    digest = content_hash(inputs)
    if digest != draft_hash:
        raise PublishConflict(C.CONFLICT_DRAFT_CHANGED, current,
                              "The draft changed after it was reviewed. Review the new diff before publishing.")
    if latest is not None and latest.content_hash == digest:
        raise PublishConflict(C.CONFLICT_NO_CHANGES, current, "The draft matches the published version.")
    summary = diff_inputs(latest.snapshot if latest else None, inputs, include_values=False)
    return _insert(db, workspace_id, number=current + 1, snapshot=inputs, digest=digest,
                   source=C.SOURCE_PUBLISH, based_on=latest.version if latest else None,
                   rolled_back_from=None, summary=summary, note=note, actor=actor, event=C.AUDIT_PUBLISHED)


def rollback(db: Session, workspace_id: uuid.UUID, target: int, *, actor: Actor, base_version: int,
             note: str | None = None) -> GuardPolicyVersion:
    """Publish a copy of version ``target`` as N+1. Draft edits are left alone."""
    _lock(db, workspace_id)
    latest = latest_version(db, workspace_id)
    if latest is None:
        raise VersionNotFound(target)
    current = _check_base(latest, base_version)
    source_row = get_version(db, workspace_id, target)
    if source_row.content_hash == latest.content_hash:
        raise PublishConflict(C.CONFLICT_NO_CHANGES, current,
                              f"Version {target} has the same content as the published version.")
    summary = diff_inputs(latest.snapshot, source_row.snapshot, include_values=False)
    return _insert(db, workspace_id, number=current + 1, snapshot=source_row.snapshot,
                   digest=source_row.content_hash, source=C.SOURCE_ROLLBACK, based_on=current,
                   rolled_back_from=target, summary=summary, note=note, actor=actor,
                   event=C.AUDIT_ROLLED_BACK)
