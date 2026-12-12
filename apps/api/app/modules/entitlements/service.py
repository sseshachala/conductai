"""Server-side entitlement and usage checks (E01-S03, #2680).

Pure functions take a plan id; `workspace_plan` reads it from the DB. Plan
transitions go through `transition_effects`, which can only ever drop optional
capabilities: protected enforcement/evidence features are asserted retained.
"""
from __future__ import annotations

from dataclasses import dataclass

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.entitlements import constants as c
from app.modules.entitlements.matrix import spec_for

log = structlog.get_logger(__name__)


def workspace_plan(db: Session, workspace_id: str) -> str:
    row = db.execute(
        text("SELECT plan FROM workspaces WHERE id = :ws"), {"ws": str(workspace_id)}
    ).fetchone()
    return row.plan if row else c.FALLBACK_PLAN


def has_feature(plan: str | None, feature: str, *, version: str = c.MATRIX_VERSION) -> bool:
    return feature in spec_for(plan, version).features


def capability_class(plan: str | None, feature: str, *, version: str = c.MATRIX_VERSION) -> str | None:
    return spec_for(plan, version).features.get(feature)


def limit_for(plan: str | None, limit: str, *, version: str = c.MATRIX_VERSION):
    """Return the plan's limit, or None when the plan does not cap it."""
    return spec_for(plan, version).limits.get(limit)


@dataclass(frozen=True)
class UsageDecision:
    allowed: bool
    limit: float | int | None
    used: float | int
    remaining: float | int | None


def check_usage(plan: str | None, limit: str, used: float | int,
                *, version: str = c.MATRIX_VERSION) -> UsageDecision:
    """`used` already counts the request being admitted; allowed while used <= limit."""
    cap = limit_for(plan, limit, version=version)
    if cap is None:
        return UsageDecision(True, None, used, None)
    return UsageDecision(used <= cap, cap, used, max(cap - used, 0))


@dataclass(frozen=True)
class TransitionEffect:
    from_plan: str
    to_plan: str
    gained: frozenset[str]
    lost: frozenset[str]
    retained_protected: frozenset[str]


def transition_effects(from_plan: str | None, to_plan: str | None,
                       *, version: str = c.MATRIX_VERSION) -> TransitionEffect:
    """Describe a plan change. Raises if it would remove enforcement/evidence."""
    src, dst = spec_for(from_plan, version), spec_for(to_plan, version)
    old, new = set(src.features), set(dst.features)
    lost = frozenset(old - new)
    if lost & c.PROTECTED_FEATURES or not c.PROTECTED_FEATURES <= new:
        log.error("entitlements.transition_rejected", from_plan=src.plan, to_plan=dst.plan,
                  lost=sorted(lost & c.PROTECTED_FEATURES))
        raise ValueError("plan transition may not remove enforcement or evidence features")
    return TransitionEffect(src.plan, dst.plan, frozenset(new - old), lost,
                            frozenset(c.PROTECTED_FEATURES))
