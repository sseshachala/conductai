"""Shareable Markdown report built only from allowlisted report fields (#2695).

Like the text report it carries rule IDs, fixed vocabulary, counts and catalog-derived
locations; configured names, values, commands, hosts and absolute paths never appear.
"""

from __future__ import annotations

from .assessment import no_findings_line, summary_lines
from .display import location
from .models import Finding, ScanReport


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|")


def _fix_lines(finding: Finding) -> list[str]:
    lines = []
    if finding.confidence and finding.confidence_basis:
        lines += [
            "",
            f"Rule `{finding.rule_id.value}` v{finding.rule_version} (ruleset `{finding.ruleset_version}`); "
            f"confidence **{finding.confidence.value}** ({finding.confidence_basis.value.replace('_', ' ')})",
        ]
    fix = finding.fix
    if fix is None:
        return lines
    lines += ["", "Manual fix (not applied by this scan):", ""]
    lines.extend(f"{n}. {step}" for n, step in enumerate(fix.steps, start=1))
    if fix.guard_command:
        lines += [
            "",
            f"Guard (optional): `{fix.guard_command}`. {fix.guard_note} "
            f"Setup guide: <{fix.guard_docs_url}>",
        ]
    lines += ["", f"Docs: <{fix.docs_url}>"]
    return lines


def markdown_report(report: ScanReport, guidance: list[dict]) -> str:
    subjects = {subject.id: subject for subject in report.subjects}
    lines = [
        "# ConductAI local scan report",
        "",
        f"- Status: `{report.status.value}`",
        f"- Ruleset: `{report.ruleset_version}` (report schema_version {report.schema_version})",
        f"- Scan ID: `{report.scan_id}` (random, not an installation identity)",
        f"- Completed: {report.completed_at}",
        "",
        "## Assessment summary",
        "",
        *(f"- {line}" for line in summary_lines(report)),
        "",
        "## Findings",
        "",
    ]
    if report.findings:
        lines += [
            "| Severity | Rule | Confidence | Title | Location |",
            "| --- | --- | --- | --- | --- |",
        ]
        for finding in report.findings:
            where = location(subjects.get(finding.subject_id), finding.scope, finding.source)
            if finding.server_index is not None:
                where += f" / MCP entry {finding.server_index}"
            confidence = finding.confidence.value if finding.confidence else "unknown"
            lines.append(
                f"| {finding.severity.value} | {finding.rule_id.value} | {confidence} | "
                f"{_cell(finding.title)} | {_cell(where)} |"
            )
        for finding in report.findings:
            lines += ["", f"### {finding.rule_id.value}: {finding.title}", ""]
            lines.append(f"Recommendation: {finding.remediation}")
            if finding.evidence:
                evidence = ", ".join(f"`{k}={v}`" for k, v in finding.evidence.items())
                lines += ["", f"Evidence: {evidence}"]
            if finding.limitation:
                lines += ["", f"Limits: {finding.limitation}"]
            lines += _fix_lines(finding)
    else:
        lines.append(no_findings_line(report))
    if report.issues:
        lines += ["", "## Incomplete coverage", ""]
        lines.extend(
            f"- {location(subjects.get(issue.subject_id), issue.scope, issue.source, issue.subject_id)}: "
            f"`{issue.code.value}`"
            for issue in report.issues
        )
    lines += [
        "",
        "## Optional protection steps",
        "",
        "Nothing below was run. These commands use the network and may change configuration when you choose to run them.",
        "",
    ]
    lines.extend(f"- `{step['command']}`: {step['description']}" for step in guidance)
    lines += ["", "## Coverage and privacy", ""]
    lines.extend(f"- {limitation}" for limitation in report.limitations)
    return "\n".join(lines)
