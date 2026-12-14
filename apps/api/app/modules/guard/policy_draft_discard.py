"""Discard the unpublished policy draft (#2687).

The draft is the live input tables (installed packs, custom rules, overrides);
the published version is a frozen snapshot of them. Discarding writes the
snapshot back into those tables so the saved policy matches what is enforced.

* Packs missing from the snapshot are uninstalled; packs it lists are
  (re)installed at the snapshot's version.
* Custom rules the snapshot does not list are disabled, not deleted, so their
  bodies are not lost; listed ones get the snapshot's persona and body.
* Overrides are replaced by the snapshot's overrides.

The caller sends the draft hash it saw, so a draft that changed in the
meantime is never thrown away unseen (409). Enforcement does not change:
clients keep the published version. One audit row records the discard.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy.orm import Session

from app.modules.guard import policy_publish_constants as C
from app.modules.guard import policy_versions as versions
from app.modules.guard.models import (
    GuardAuditEvent,
    GuardRuleOverride,
    WorkspaceCustomRule,
    WorkspaceSkillPack,
    chain_begin,
    chain_seal,
)

log = structlog.get_logger(__name__)


@dataclass
class DiscardResult:
    discarded: dict[str, int]
    matches_published: bool
    remaining_changes: int


def _ts(value: Any) -> datetime | None:
    return versions._parse_ts(value)


def _restore_packs(db: Session, ws: uuid.UUID, snapshot: dict[str, Any], actor: versions.Actor) -> None:
    wanted = {p["slug"]: p.get("version") for p in snapshot.get("packs") or []}
    rows = {r.pack_slug: r for r in db.query(WorkspaceSkillPack).filter(WorkspaceSkillPack.workspace_id == ws)}
    for slug, row in rows.items():
        if slug not in wanted:
            db.delete(row)
    now = datetime.now(timezone.utc)
    for slug, version in wanted.items():
        row = rows.get(slug)
        if row is None:
            db.add(WorkspaceSkillPack(workspace_id=ws, pack_slug=slug, pinned_version=version,
                                      installed_by=actor.user_id, installed_at=now))
        elif row.pinned_version and row.pinned_version != version:
            row.pinned_version = version


def _restore_custom_rules(db: Session, ws: uuid.UUID, snapshot: dict[str, Any], actor: versions.Actor) -> None:
    wanted = {c["rule_id"]: c for c in snapshot.get("custom_rules") or []}
    rows = {r.rule_id: r for r in db.query(WorkspaceCustomRule).filter(WorkspaceCustomRule.workspace_id == ws)}
    now = datetime.now(timezone.utc)
    for rule_id, row in rows.items():
        want = wanted.get(rule_id)
        if want is None:
            if row.enabled:
                row.enabled, row.updated_at = False, now
        elif not row.enabled or row.persona != want["persona"] or dict(row.body or {}) != want["body"]:
            row.enabled, row.persona, row.body, row.updated_at = True, want["persona"], want["body"], now
    for rule_id, want in wanted.items():
        if rule_id not in rows:
            db.add(WorkspaceCustomRule(workspace_id=ws, rule_id=rule_id, persona=want["persona"],
                                       body=want["body"], enabled=True, created_by=actor.user_id,
                                       created_at=now, updated_at=now))


def _restore_overrides(db: Session, ws: uuid.UUID, snapshot: dict[str, Any], actor: versions.Actor) -> None:
    wanted = {o["rule_id"]: o for o in snapshot.get("overrides") or []}
    rows = {r.rule_id: r for r in db.query(GuardRuleOverride).filter(GuardRuleOverride.workspace_id == ws)}
    now = datetime.now(timezone.utc)
    for rule_id, row in rows.items():
        if rule_id not in wanted:
            db.delete(row)
    for rule_id, want in wanted.items():
        row = rows.get(rule_id)
        if row is None:
            row = GuardRuleOverride(workspace_id=ws, rule_id=rule_id, overridden_by=actor.user_id, overridden_at=now)
            db.add(row)
        row.action = want.get("action")
        row.disabled = bool(want.get("disabled"))
        row.custom_message = want.get("custom_message")
        row.reason = want.get("reason")
        row.expires_at = _ts(want.get("expires_at"))


def _audit(db: Session, ws: uuid.UUID, actor: versions.Actor, base: int, counts: dict[str, int]) -> None:
    ts, prev = chain_begin(db, ws)
    db.add(chain_seal(GuardAuditEvent(
        workspace_id=ws, clerk_user_id=actor.user_id, user_email=actor.email, ai_tool="platform",
        tool_call=C.AUDIT_DRAFT_DISCARDED, decision="allowed", rule_id=C.AUDIT_RULE_ID,
        input_summary=(f"restored_to_version={base} added={counts['added']} removed={counts['removed']} "
                       f"changed={counts['changed']}")[:500],
        ts=ts, previous_hash=prev,
    )))


def discard_draft(db: Session, ws: uuid.UUID, *, actor: versions.Actor, base_version: int,
                  draft_hash: str) -> DiscardResult:
    """Reset the saved policy to the published version. Raises PublishConflict."""
    versions._lock(db, ws)
    latest = versions.latest_version(db, ws)
    if latest is None:
        raise versions.PublishConflict(C.CONFLICT_NO_VERSION, 0,
                                       "There is no published version to go back to.")
    current = versions._check_base(latest, base_version)
    inputs = versions.draft_inputs(db, ws)
    digest = versions.content_hash(inputs)
    if digest != draft_hash:
        raise versions.PublishConflict(C.CONFLICT_DRAFT_CHANGED, current,
                                       "The draft changed after you looked at it. Review it again before discarding.")
    if digest == latest.content_hash:
        raise versions.PublishConflict(C.CONFLICT_NO_CHANGES, current, "There are no draft changes to discard.")
    counts = versions.diff_inputs(latest.snapshot, inputs, include_values=False)["counts"]
    snapshot = latest.snapshot or {}
    try:
        _restore_packs(db, ws, snapshot, actor)
        _restore_custom_rules(db, ws, snapshot, actor)
        _restore_overrides(db, ws, snapshot, actor)
        db.flush()
        _audit(db, ws, actor, current, counts)
        db.commit()
    except Exception:
        db.rollback()
        raise
    after = versions.draft_inputs(db, ws)
    remaining = versions.diff_inputs(snapshot, after, include_values=False)["counts"]
    left = remaining["added"] + remaining["removed"] + remaining["changed"]
    matches = versions.content_hash(after) == latest.content_hash
    log.info("guard.policy.draft_discarded", workspace_id=str(ws), version=current,
             added=counts["added"], removed=counts["removed"], changed=counts["changed"],
             matches_published=matches, remaining=left)
    return DiscardResult(discarded=counts, matches_published=matches, remaining_changes=left)
