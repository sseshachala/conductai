"""Finding confidence, manual fixes and the assessment summary (#2695).

Everything here is derived from the already-sanitized report: rule metadata and fix
text are fixed vocabularies, so no configured value can reach the output. Nothing is
applied; fixes are manual steps and an optional Guard command for the user to run.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Optional

from .constants import (
    SEVERITY_RANK,
    TOOL_SETUP_COMMAND,
    TOOL_VERIFY_COMMAND,
    ConfigurationStatus,
    ScanStatus,
    Severity,
)
from .display import conduct_entry_frameworks
from .finding_constants import (
    DEFAULT_LIMITATIONS,
    FIX_STEPS,
    FIXES_DOCS_URL,
    GUARD_DOCS_URL,
    NO_FINDINGS_COMPLETE,
    NO_FINDINGS_FAILED,
    NO_FINDINGS_PARTIAL,
    REPORT_SCHEMA_FILE,
    GUARD_RULES,
    GUARD_SETUP_NOTE,
    GUARD_VERIFY_NOTE,
    RERUN_STEP,
    RULE_METADATA,
    FindingConfidence,
)
from .mcp_config_constants import CONFIG_RULE_DETAILS
from .models import Assessment, ClientPosture, Finding, FindingFix, ScanReport

SEVERITY_ORDER = (Severity.HIGH, Severity.MEDIUM, Severity.LOW)
CONFIDENCE_ORDER = (FindingConfidence.HIGH, FindingConfidence.MEDIUM, FindingConfidence.LOW)


def report_schema_text() -> str:
    """The bundled, versioned JSON Schema for ``--format json`` reports."""
    return (Path(__file__).parent / "schemas" / REPORT_SCHEMA_FILE).read_text(encoding="utf-8")


def _counts(values, order) -> dict[str, int]:
    tally = Counter(values)
    return {item.value: tally.get(item, 0) for item in order}


def _fix(finding: Finding, framework: Optional[str], managed: set[str]) -> FindingFix:
    fix = FindingFix(
        steps=[*FIX_STEPS[finding.rule_id], RERUN_STEP], docs_url=FIXES_DOCS_URL
    )
    if framework and finding.rule_id in GUARD_RULES:
        fix.guard_docs_url = GUARD_DOCS_URL
        if framework in managed:
            fix.guard_command = TOOL_VERIFY_COMMAND.format(tool=framework)
            fix.guard_note = GUARD_VERIFY_NOTE
        else:
            fix.guard_command = TOOL_SETUP_COMMAND.format(tool=framework)
            fix.guard_note = GUARD_SETUP_NOTE
    return fix


def _posture(report: ScanReport, managed: set[str]) -> list[ClientPosture]:
    clients = []
    for subject in report.subjects:
        own = [f for f in report.findings if f.subject_id == subject.id]
        partial = subject.configuration_status == ConfigurationStatus.INCOMPLETE or any(
            issue.subject_id == subject.id for issue in report.issues
        )
        highest = max(
            (f.severity for f in own), key=SEVERITY_RANK.__getitem__, default=None
        )
        clients.append(
            ClientPosture(
                subject_id=subject.id,
                framework=subject.framework,
                coverage=ScanStatus.PARTIAL if partial else ScanStatus.COMPLETE,
                configuration_status=subject.configuration_status,
                mcp_server_count=subject.mcp_server_count,
                finding_count=len(own),
                highest_severity=highest,
                by_severity=_counts((f.severity for f in own), SEVERITY_ORDER),
                conduct_entry_configured=subject.framework in managed,
                protection_status=subject.protection_status,
            )
        )
    return clients


def assess(report: ScanReport) -> ScanReport:
    """Attach rule metadata and manual fixes to findings, then summarize. Idempotent."""
    managed = conduct_entry_frameworks(report)
    frameworks = {subject.id: subject.framework for subject in report.subjects}
    for finding in report.findings:
        revision, confidence, basis = RULE_METADATA[finding.rule_id]
        finding.rule_version = revision
        finding.ruleset_version = report.ruleset_version
        finding.confidence = confidence
        finding.confidence_basis = basis
        if finding.limitation is None:
            config = CONFIG_RULE_DETAILS.get(finding.rule_id)
            finding.limitation = DEFAULT_LIMITATIONS.get(finding.rule_id) or (
                config[3] if config else None
            )
        finding.fix = _fix(finding, frameworks.get(finding.subject_id), managed)
    report.assessment = Assessment(
        coverage=report.status,
        coverage_issues=dict(sorted(Counter(i.code.value for i in report.issues).items())),
        finding_count=len(report.findings),
        by_severity=_counts((f.severity for f in report.findings), SEVERITY_ORDER),
        by_confidence=_counts((f.confidence for f in report.findings), CONFIDENCE_ORDER),
        by_rule=dict(sorted(Counter(f.rule_id.value for f in report.findings).items())),
        clients=_posture(report, managed),
    )
    return report


def no_findings_line(report: ScanReport) -> str:
    """Zero-finding message that keeps partial and failed coverage distinct from complete."""
    if report.status == ScanStatus.FAILED:
        return NO_FINDINGS_FAILED
    if report.status == ScanStatus.PARTIAL:
        return NO_FINDINGS_PARTIAL
    return NO_FINDINGS_COMPLETE


def _joined(counts: dict[str, int]) -> str:
    return ", ".join(f"{count} {name}" for name, count in counts.items())


def summary_lines(report: ScanReport) -> list[str]:
    """Plain-text assessment summary; shared by the text and Markdown reports."""
    summary = report.assessment or assess(report).assessment
    lines = [
        f"Coverage: {summary.coverage.value}"
        + (
            " (" + ", ".join(f"{code} x{n}" for code, n in summary.coverage_issues.items()) + ")"
            if summary.coverage_issues
            else ""
        ),
        f"Findings: {summary.finding_count} ({_joined(summary.by_severity)})",
        f"Confidence: {_joined(summary.by_confidence)}",
    ]
    for client in summary.clients:
        highest = client.highest_severity.value if client.highest_severity else "none"
        lines.append(
            f"{client.framework}: {client.finding_count} "
            f"finding{'' if client.finding_count == 1 else 's'} (highest: {highest}); "
            f"coverage {client.coverage.value}; protection {client.protection_status}"
        )
    lines.append(
        "Not assessed: " + ", ".join(gap.value.replace("_", " ") for gap in summary.not_assessed)
    )
    lines.append(summary.statement)
    return lines


def finding_detail_lines(finding: Finding) -> list[str]:
    """Rule version, confidence and the manual fix for one finding (unindented)."""
    lines = []
    if finding.confidence is not None and finding.confidence_basis is not None:
        lines.append(
            f"Rule: {finding.rule_id.value} v{finding.rule_version} "
            f"(ruleset {finding.ruleset_version}); confidence {finding.confidence.value} "
            f"({finding.confidence_basis.value.replace('_', ' ')})"
        )
    if finding.fix is not None:
        lines.append("Manual fix (not applied by this scan):")
        lines.extend(f"  {n}. {step}" for n, step in enumerate(finding.fix.steps, start=1))
        if finding.fix.guard_command:
            lines.append(f"Guard: {finding.fix.guard_command}")
            lines.append(f"  {finding.fix.guard_note}")
            lines.append(f"  Guard setup guide: {finding.fix.guard_docs_url}")
        lines.append(f"Docs: {finding.fix.docs_url}")
    return lines
