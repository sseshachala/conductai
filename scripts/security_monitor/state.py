"""Dedupe state between runs and state-change detection.

State holds only check names, pass/fail words, and finding keys/labels;
no URLs, tokens or response content.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from constants import FAIL, PASS, STATE_VERSION, UNAVAILABLE
from probes import CheckResult


@dataclass
class Changes:
    new_failures: list[CheckResult] = field(default_factory=list)
    recoveries: list[CheckResult] = field(default_factory=list)
    new_findings: dict[str, str] = field(default_factory=dict)
    resolved_findings: dict[str, str] = field(default_factory=dict)

    @property
    def any(self) -> bool:
        return bool(self.new_failures or self.recoveries or self.new_findings
                    or self.resolved_findings)


def empty_state() -> dict:
    return {"version": STATE_VERSION, "checks": {}, "findings": {}}


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return empty_state()
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        return empty_state()
    data.setdefault("checks", {})
    data.setdefault("findings", {})
    return data


def save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True))


def build_state(probe_results: list[CheckResult], findings: dict[str, str]) -> dict:
    return {
        "version": STATE_VERSION,
        "checks": {r.name: r.status for r in probe_results},
        "findings": dict(sorted(findings.items())),
    }


def merge_findings(prev: dict, current: dict[str, str], unavailable_sources: set[str]) -> dict[str, str]:
    """Carry forward previous findings for sources that could not be read this run,
    so a transient 403/404 is not reported as resolved and then new again."""
    merged = dict(current)
    for key, label in (prev.get("findings") or {}).items():
        if key.split(":", 1)[0] in unavailable_sources:
            merged.setdefault(key, label)
    return merged


def diff(prev: dict, probe_results: list[CheckResult], findings: dict[str, str]) -> Changes:
    """Compare this run with the previous state.

    - A check that is FAIL now and was not FAIL before is a new failure.
    - A check that is PASS now and was FAIL before is a recovery.
    - UNAVAILABLE never alerts and keeps the previous status for comparison.
    """
    changes = Changes()
    prev_checks = prev.get("checks") or {}
    for r in probe_results:
        before = prev_checks.get(r.name)
        if r.status == FAIL and before != FAIL:
            changes.new_failures.append(r)
        elif r.status == PASS and before == FAIL:
            changes.recoveries.append(r)
    prev_findings = prev.get("findings") or {}
    changes.new_findings = {k: v for k, v in findings.items() if k not in prev_findings}
    changes.resolved_findings = {k: v for k, v in prev_findings.items() if k not in findings}
    return changes


def carry_unavailable(prev: dict, probe_results: list[CheckResult]) -> list[CheckResult]:
    """For state persistence, keep the previous word for UNAVAILABLE checks."""
    prev_checks = prev.get("checks") or {}
    out = []
    for r in probe_results:
        if r.status == UNAVAILABLE and r.name in prev_checks:
            out.append(CheckResult(r.name, prev_checks[r.name], r.detail, r.category))
        else:
            out.append(r)
    return out
