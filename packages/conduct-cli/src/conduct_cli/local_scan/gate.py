"""CI exit gate for ``conduct scan``: severity threshold and rule ignores.

Ignored rules and findings below the threshold stay in the report; they only
stop affecting the exit code, so the output never hides a finding.
"""

from __future__ import annotations

import argparse
from typing import Iterable, Optional

from .constants import SEVERITY_RANK, Rule, Severity
from .models import Finding

RULE_IDS = tuple(rule.value for rule in Rule)
SEVERITY_CHOICES = tuple(severity.value for severity in Severity)


def rule_id(value: str) -> str:
    """argparse type: accept a known rule ID, case-insensitively."""
    candidate = value.strip().upper()
    if candidate not in RULE_IDS:
        raise argparse.ArgumentTypeError("unknown rule ID")
    return candidate


def threshold(fail_on: Optional[str], fail_on_findings: bool) -> Optional[Severity]:
    """Resolve the effective threshold; ``--fail-on-findings`` means any severity."""
    if fail_on:
        return Severity(fail_on)
    return Severity.LOW if fail_on_findings else None


def gating_findings(
    findings: Iterable[Finding], minimum: Optional[Severity], ignored: Iterable[str]
) -> list[Finding]:
    """Findings that should fail the run under this threshold and ignore list."""
    if minimum is None:
        return []
    skip = set(ignored)
    floor = SEVERITY_RANK[minimum]
    return [
        f
        for f in findings
        if f.rule_id.value not in skip and SEVERITY_RANK[f.severity] >= floor
    ]
