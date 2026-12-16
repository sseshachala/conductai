"""
Policy engine — compute_policy().

Resolves the active rule set for a workspace+persona by:
  1. Collecting rules from all installed skill packs (latest version unless pinned)
  2. Applying workspace overrides (disable or change action)
  3. Caching the result in guard_policy_cache
  4. Returning the cached payload on subsequent calls until invalidated

Cache invalidation: call invalidate_policy_cache(db, workspace_id) whenever
  - a skill pack is installed or removed
  - a GuardRuleOverride is created, updated, or deleted
  - the workspace persona changes
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.modules.guard.models import (
    GuardPolicyCache,
    GuardRuleOverride,
    SkillPack,
    WorkspaceCustomRule,
    WorkspaceSkillPack,
)
from app.modules.guard.enforcement import derive_gates, rule_personas

#: ``"proxy"`` kept for backward compat; new writes should use ``"gateway"``.
PERSONAS = ["agent", "proxy", "gateway"]

ACTION_RESTRICTIVENESS = {
    "allow": 0,
    "audit": 1,
    "inject": 2,
    "warn": 3,
    "approval": 4,
    "block": 5,
}
VALID_ACTIONS = frozenset({"audit", "inject", "warn", "approval", "block"})


def _skill_pack_version_key(version: str) -> tuple[tuple[int, int | str], ...]:
    """Sort dotted versions numerically while retaining deterministic fallback."""
    parts: list[tuple[int, int | str]] = []
    for part in version.split("."):
        parts.append((1, int(part)) if part.isdigit() else (0, part))
    return tuple(parts)


def is_action_relaxing(base_action: str | None, override_action: str | None) -> bool:
    """Return whether a known override action weakens a known base action."""
    if not override_action or override_action == base_action:
        return False
    if base_action not in ACTION_RESTRICTIVENESS or override_action not in ACTION_RESTRICTIVENESS:
        return True
    return ACTION_RESTRICTIVENESS[override_action] < ACTION_RESTRICTIVENESS[base_action]


def is_exception_active(
    override: GuardRuleOverride,
    base_action: str | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Security-relaxing overrides are active only with reason + future expiry."""
    relaxing = bool(override.disabled or is_action_relaxing(base_action, override.action))
    if not relaxing:
        return False
    current_time = now or datetime.now(timezone.utc)
    return bool(
        override.reason
        and override.reason.strip()
        and override.expires_at is not None
        and override.expires_at > current_time
    )


# ── Public API ────────────────────────────────────────────────────────────────

def compute_policy(db: Session, workspace_id: uuid.UUID, persona: str) -> list[dict]:
    """Return active rules for workspace+persona. Served from cache when fresh.

    When the workspace has a published policy version (#2687 slice 3), the
    rules come only from that immutable snapshot; edits to the live tables are
    an unpublished draft. Without one (direct mode) the live tables apply.

    PR 6c: front-cached in-process. On hit the DB probes below are
    skipped. TTL + generation fence + bus invalidation guarantee the
    cache never returns rules older than the last
    ``invalidate_policy_cache`` emit for the workspace.
    """
    from app.core.effective_policy_cache import get_effective_policy_cache
    from app.modules.guard import policy_versions as _versions
    mem_cache = get_effective_policy_cache()
    hit = mem_cache.get(workspace_id, persona)
    if hit is not None:
        return hit
    fence = mem_cache.capture_fence(workspace_id)

    published = _versions.latest_version(db, workspace_id)
    cached = db.get(GuardPolicyCache, (workspace_id, persona))
    if cached:
        if published is not None:
            fresh = _versions.cache_matches(cached, published)
        else:
            fresh = _direct_cache_fresh(db, workspace_id, cached)
        if fresh:
            mem_cache.put_if_fresh(workspace_id, persona, cached.payload, fence)
            return cached.payload
        db.delete(cached)
        db.flush()

    now = datetime.now(timezone.utc)
    if published is not None:
        rules = build_from_inputs(published.snapshot, persona, now)
        prefix = _versions.hash_prefix(published.version)
    else:
        rules = _build_rules(db, workspace_id, persona)
        prefix = ""
    _write_cache(db, workspace_id, persona, rules, prefix=prefix)
    mem_cache.put_if_fresh(workspace_id, persona, rules, fence)
    return rules


def _direct_cache_fresh(db: Session, workspace_id: uuid.UUID, cached: GuardPolicyCache) -> bool:
    """Direct mode: the cache is stale once an exception expired or a pack changed."""
    if isinstance(cached.version_hash, str) and cached.version_hash.startswith("v"):
        return False  # written from a published version that no longer exists
    now = datetime.now(timezone.utc)
    crossed_expiry = (
        db.query(GuardRuleOverride)
        .filter(
            GuardRuleOverride.workspace_id == workspace_id,
            GuardRuleOverride.expires_at.isnot(None),
            GuardRuleOverride.expires_at <= now,
            GuardRuleOverride.expires_at > cached.computed_at,
        )
        .first()
    )
    # ponytail: also invalidate on pack-version bump — any installed pack
    # whose row was written after the cache means the catalog changed and
    # cached rules may be stale (see: no-env-read dropped from a workspace
    # cache after a new conduct-base version landed with the rule).
    newer_pack = (
        db.query(SkillPack)
        .join(WorkspaceSkillPack, WorkspaceSkillPack.pack_slug == SkillPack.slug)
        .filter(WorkspaceSkillPack.workspace_id == workspace_id)
        .filter(SkillPack.created_at > cached.computed_at)
        .first()
    )
    return not crossed_expiry and not newer_pack


def invalidate_policy_cache(db: Session, workspace_id: uuid.UUID) -> None:
    """Wipe all cached personas for a workspace. Call after any policy change."""
    db.query(GuardPolicyCache).filter(
        GuardPolicyCache.workspace_id == workspace_id
    ).delete(synchronize_session="fetch")
    # Also expire the session identity map so any cached ORM instances are
    # rediscovered from the DB on the next compute_policy() call. Without this,
    # db.get(GuardPolicyCache, ...) in the same session returns a stale row.
    db.expire_all()
    # PR 6c: drop the in-process front-cache so this thread cannot see a
    # stale value on the very next compute_policy call.
    try:
        from app.core.effective_policy_cache import get_effective_policy_cache
        get_effective_policy_cache().invalidate_workspace(workspace_id)
    except Exception:
        pass
    # Push invalidation to WebSocket clients (conduct-daemon instances)
    try:
        from app.modules.guard.routers.ws import publish_policy_invalidated
        publish_policy_invalidated(workspace_id)
    except Exception:
        pass  # Redis unavailable must never block a policy write
    # PR 6c: fan out to peer workers via the invalidation bus so their
    # in-process caches drop the same entries within milliseconds.
    try:
        from app.core.policy_events import publish_policy_invalidated as _bus_publish
        _bus_publish(str(workspace_id))
    except Exception:
        pass  # bus unavailable must never block a policy write


# ── Internal ──────────────────────────────────────────────────────────────────

def _build_rules(
    db: Session,
    workspace_id: uuid.UUID,
    persona: str,
    restrict_to_pack: str | None = None,
) -> list[dict]:
    """Build the live (saved, possibly unpublished) ruleset for a workspace + persona.

    When ``restrict_to_pack`` is set (#1737 guard_test PR 5), the merge scope
    narrows to ``conduct-base`` + the named pack, workspace custom rules and
    overrides are skipped. The result is 'what this pack ships, in isolation'
    — for pack authors and CI, not production traffic.
    """
    inputs = collect_inputs(db, workspace_id, restrict_to_pack=restrict_to_pack)
    return build_from_inputs(inputs, persona, datetime.now(timezone.utc))


def collect_inputs(
    db: Session,
    workspace_id: uuid.UUID,
    restrict_to_pack: str | None = None,
) -> dict[str, Any]:
    """Snapshot the live policy inputs as JSON-native data.

    ``pack_rules`` keeps every installed pack's rules in merge order
    (precedence ASC then installed_at ASC, so later entries win on rule_id),
    already stamped with ``source_pack``. ``custom_rules`` holds enabled
    custom rules. ``overrides`` keeps exception metadata so expiry is
    evaluated at serve time, not frozen at publish time.
    """
    q = db.query(WorkspaceSkillPack).filter(WorkspaceSkillPack.workspace_id == workspace_id)
    if restrict_to_pack:
        q = q.filter(WorkspaceSkillPack.pack_slug.in_(["conduct-base", restrict_to_pack]))
    installed = q.order_by(
        WorkspaceSkillPack.precedence.asc(), WorkspaceSkillPack.installed_at.asc()
    ).all()

    pack_rules: list[dict] = []
    packs: list[dict] = []
    for wp in installed:
        pack = _get_pack(db, wp.pack_slug, wp.pinned_version)
        if not pack:
            continue
        packs.append({"slug": wp.pack_slug, "version": pack.version})
        for rule in pack.rules:
            # #1048: stamp source_pack so downstream (sync response, audit,
            # debugging) can trace 'which pack put this rule into my cache'.
            pack_rules.append({**rule, "source_pack": wp.pack_slug})

    customs = [] if restrict_to_pack else (
        db.query(WorkspaceCustomRule)
        .filter(
            WorkspaceCustomRule.workspace_id == workspace_id,
            WorkspaceCustomRule.enabled.is_(True),
        )
        .all()
    )
    overrides = [] if restrict_to_pack else (
        db.query(GuardRuleOverride)
        .filter(GuardRuleOverride.workspace_id == workspace_id)
        .all()
    )
    # Sorted so the snapshot (and its content hash) is deterministic.
    customs = sorted(customs, key=lambda c: str(c.rule_id))
    overrides = sorted(overrides, key=lambda o: str(o.rule_id))
    return {
        "packs": packs,
        "pack_rules": pack_rules,
        "custom_rules": [
            {"rule_id": c.rule_id, "persona": c.persona, "body": dict(c.body or {})}
            for c in customs
        ],
        "overrides": [
            {
                "rule_id": o.rule_id,
                "action": o.action,
                "disabled": bool(o.disabled),
                "custom_message": o.custom_message,
                "reason": o.reason,
                "expires_at": o.expires_at.isoformat() if o.expires_at else None,
            }
            for o in overrides
        ],
    }


def _override_view(raw: dict) -> SimpleNamespace:
    expires = raw.get("expires_at")
    if isinstance(expires, str):
        expires = datetime.fromisoformat(expires)
    return SimpleNamespace(
        rule_id=raw.get("rule_id"), action=raw.get("action"), disabled=bool(raw.get("disabled")),
        custom_message=raw.get("custom_message"), reason=raw.get("reason"), expires_at=expires,
    )


def build_from_inputs(inputs: dict[str, Any], persona: str, now: datetime) -> list[dict]:
    """Resolve policy inputs (live or a published snapshot) into persona rules."""
    rules: dict[str, dict] = {}
    # 1. pack rules, filtered by persona; later entries win on rule_id collision.
    for rule in inputs.get("pack_rules") or []:
        if persona not in rule_personas(rule):
            continue
        body = dict(rule)
        # #1733/#1750-A: gates are locked to [action, prompt, response].
        # Derived from persona for legacy rules; explicit on new rules.
        body["gates"] = derive_gates(body)
        rules[rule["id"]] = body

    # 1b. workspace custom rules on top (workspace-defined wins on rule_id collision)
    for c in inputs.get("custom_rules") or []:
        if c.get("persona") not in (persona, None):
            continue
        body = dict(c.get("body") or {})
        body.setdefault("id", c["rule_id"])
        affinity = body.get("persona_affinity", PERSONAS)
        if persona not in affinity:
            continue
        body["gates"] = derive_gates(body)  # #1733/#1750-A
        rules[c["rule_id"]] = body

    # 2. workspace overrides; security-relaxing ones need a reason and future expiry.
    for o in (_override_view(raw) for raw in inputs.get("overrides") or []):
        if o.rule_id not in rules:
            continue
        base_action = rules[o.rule_id].get("action", "block")
        relaxing_action = is_action_relaxing(base_action, o.action)
        requires_expiry = bool(o.disabled or relaxing_action)
        exception_active = is_exception_active(o, base_action, now=now)

        if o.disabled and exception_active:
            del rules[o.rule_id]
        else:
            if (
                o.action in VALID_ACTIONS
                and (not requires_expiry or exception_active)
            ):
                rules[o.rule_id]["action"] = o.action
            if o.custom_message:
                rules[o.rule_id]["message"] = o.custom_message

    # #1141: retire standalone action:inject → audit + inject_guidance=true.
    # Decouples decision (block/warn/audit/approval) from side-effect (nudge model).
    for rule in rules.values():
        if rule.get("action") == "inject":
            rule["action"] = "audit"
            rule["inject_guidance"] = True

    return list(rules.values())


def _get_pack(db: Session, slug: str, pinned_version: str | None) -> SkillPack | None:
    if pinned_version:
        return db.get(SkillPack, (slug, pinned_version))
    # Pick the latest version from the key columns only; loading every
    # version's rules JSONB (25+ rows for conduct-base) just to discard it was
    # the bulk of GET /guard/policies row transfer.
    versions = [v for (v,) in db.query(SkillPack.version).filter(SkillPack.slug == slug).all()]
    if not versions:
        return None
    return db.get(SkillPack, (slug, max(versions, key=_skill_pack_version_key)))


def latest_pack(db: Session, slug: str, pinned_version: str | None = None) -> SkillPack | None:
    """The pack row enforcement uses: the pinned version, else the numerically
    highest one ("2.19.1" > "2.9.0"). Display paths must use this too; ordering
    the version column as text picks 2.9.0 over 2.19.1."""
    return _get_pack(db, slug, pinned_version)


def latest_per_slug(packs: list[SkillPack]) -> list[SkillPack]:
    """Keep only each slug's numerically highest version, in slug order."""
    best: dict[str, SkillPack] = {}
    for pack in packs:
        current = best.get(pack.slug)
        if current is None or _skill_pack_version_key(pack.version) > _skill_pack_version_key(current.version):
            best[pack.slug] = pack
    return [best[slug] for slug in sorted(best)]


def _write_cache(
    db: Session,
    workspace_id: uuid.UUID,
    persona: str,
    rules: list[dict],
    prefix: str = "",
) -> None:
    # ``prefix`` carries the published version number so a publish or
    # rollback always changes the hash that approvals are bound to.
    version_hash = prefix + hashlib.sha256(
        json.dumps(rules, sort_keys=True).encode()
    ).hexdigest()[:16]

    existing = db.get(GuardPolicyCache, (workspace_id, persona))
    if existing:
        existing.payload = rules
        existing.version_hash = version_hash
        existing.computed_at = datetime.now(timezone.utc)
    else:
        db.add(GuardPolicyCache(
            workspace_id=workspace_id,
            persona=persona,
            payload=rules,
            version_hash=version_hash,
            computed_at=datetime.now(timezone.utc),
        ))



# ── Canonical workspace resolution ────────────────────────────────────────────
# Shared by proxy.py and guard_block.py — lives here to avoid cross-layer imports.

from functools import lru_cache as _lru_cache
from app.core.database import SessionLocal as _SessionLocal
from app.models.workspace import Workspace as _Workspace


def _resolve_canonical_workspace(db: Session, workspace_id: str) -> str:
    """Return oldest workspace under the same owner. Falls back to workspace_id."""
    try:
        ws = db.query(_Workspace).filter(_Workspace.id == uuid.UUID(workspace_id)).first()
    except Exception:
        return workspace_id
    if ws and ws.owner_id:
        canonical = (
            db.query(_Workspace)
            .filter(_Workspace.owner_id == ws.owner_id)
            .order_by(_Workspace.created_at.asc())
            .first()
        )
        if canonical:
            return str(canonical.id)
    return workspace_id


@_lru_cache(maxsize=256)
def canonical_workspace_id(workspace_id: str) -> str:
    """Cached version — one DB round-trip per unique workspace_id per worker."""
    db = _SessionLocal()
    try:
        return _resolve_canonical_workspace(db, workspace_id)
    finally:
        db.close()
