"""Finding, rule context and rule contract for gatekeeper detectors."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Finding:
    """One detection. ``fingerprint`` must be stable for the same ongoing issue
    (e.g. rule id + domain + hour bucket) so alerts dedupe across runs.

    Never put secrets, tokens, raw IPs or full email addresses in ``detail``
    or ``evidence``: domains, counts, ids and hashed keys only.
    """
    rule_id: str
    severity: str           # one of constants.SEVERITIES
    title: str
    detail: str
    fingerprint: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuleContext:
    db: Session                    # platform session; RLS-forced tables need per-workspace context
    redis: Any                     # sync redis client or None
    now: datetime                  # timezone-aware UTC
    http_counts: Callable[[int], dict[str, int]]  # minutes -> summed counter fields


class Rule(Protocol):
    id: str
    description: str

    def __call__(self, ctx: RuleContext) -> list[Finding]: ...
