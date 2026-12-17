"""Offline command, bounded diagnostics and explicit online-protection handoff."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

from .constants import (
    EVENT_COMPLETED,
    EVENT_FAILED,
    EVENT_STARTED,
    EXIT_FINDINGS,
    EXIT_INCOMPLETE,
    EXIT_SUCCESS,
    LOGIN_COMMAND,
    NOT_ASSESSED,
    POLICY_PREVIEW_COMMAND,
    TOOL_SETUP_COMMAND,
    TOOL_VERIFY_COMMAND,
    WORKSPACE_COMMAND,
    IssueCode,
    ScanStatus,
)
from .assessment import (
    assess,
    finding_detail_lines,
    no_findings_line,
    report_schema_text,
    summary_lines,
)
from .display import conduct_entry_frameworks, location, scope_label, source_display, tool_step_lines
from .gate import SEVERITY_CHOICES, gating_findings, rule_id, threshold
from .inventory_constants import EvidenceStatus, PermissionStatus
from .permission_analysis import authority_lines
from .markdown import markdown_report
from .models import McpServer, ScanIssue, ScanReport, Subject
from .scanner import scan, timestamp


class ScanParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse's default repeats arbitrary input, which can contain credentials.
        self.exit(EXIT_INCOMPLETE, "Invalid scan arguments. Run conduct scan --help.\n")


def _event(
    event: str, scan_id: str, level: str = "info", status: str | None = None
) -> None:
    """Separate from the authenticated logger: no handlers, files or telemetry sinks."""
    metadata = {
        "event": event,
        "scan_id": scan_id,
        "level": level,
        "component": "local_scan",
        "timestamp": timestamp(),
    }
    if status is not None:
        metadata["status"] = status
    print(json.dumps(metadata), file=sys.stderr)


# Account/workspace/policy-preview steps precede the per-tool steps.
ACCOUNT_STEP_COUNT = 3


def protection_steps(report: ScanReport) -> list[dict]:
    steps = [
        {
            "command": LOGIN_COMMAND,
            "description": "Optional: sign in or create an account online, without installing hooks.",
        },
        {
            "command": WORKSPACE_COMMAND,
            "description": "Review available workspaces and select the intended workspace.",
        },
        {
            "command": POLICY_PREVIEW_COMMAND,
            "description": "Fetch and preview workspace policies online before applying setup.",
        },
    ]
    managed = conduct_entry_frameworks(report)
    for subject in report.subjects:
        if subject.framework not in managed:
            steps.append(
                {
                    "command": TOOL_SETUP_COMMAND.format(tool=subject.framework),
                    "description": "Only after review: change this tool's hooks, MCP and supported routing configuration.",
                }
            )
        steps.extend(
            [
                {
                    "command": TOOL_VERIFY_COMMAND.format(tool=subject.framework),
                    "description": "After restarting the tool: inspect configuration and gateway connectivity; enforcement remains unverified.",
                },
            ]
        )
    return steps


def _label(value: str) -> str:
    return value.replace("_", " ")


def _server_line(server: McpServer, subject: Subject | None) -> str:
    """One concise line per reference; the record itself carries no configured values."""
    where = f"{location(subject, server.scope, server.source)} / MCP entry {server.server_index}"
    if server.evidence_status != EvidenceStatus.OBSERVED:
        return f"  {where}: {_label(server.evidence_status.value)}; not assessed"
    shape = server.transport.value
    if server.launcher:
        shape += f" via {server.launcher}"
        if server.package_version_pinned is not None:
            shape += " (pinned)" if server.package_version_pinned else " (unpinned)"
    elif server.command_location:
        shape += f" ({server.command_location.value} command)"
    for endpoint in server.endpoints:
        shape += f"; {endpoint.scheme} {_label(endpoint.host_kind.value)}"
    permissions = server.tool_permissions
    declared = _label(permissions.status.value)
    if permissions.status == PermissionStatus.DECLARED:
        counts = [
            f"{len(values)} {kind}"
            for kind, values in (
                ("allowed", permissions.allowed_tools),
                ("denied", permissions.denied_tools),
                ("ask", permissions.ask_tools),
            )
            if values is not None
        ]
        if permissions.allows_all_tools:
            counts[0] = "all allowed (*)"
        declared = ", ".join(counts)
    parts = [
        shape,
        "auth: " + ", ".join(_label(kind.value) for kind in server.auth_evidence),
        f"tool permissions: {declared}",
    ]
    if server.tools_status != NOT_ASSESSED:
        parts.append(f"tools offered: {_label(server.tools_status)}")
    if server.disabled:
        parts.append("disabled")
    if server.overridden_by_scope:
        parts.append(f"documented override by {server.overridden_by_scope} scope")
    if server.conduct_managed:
        parts.append("Conduct-managed entry shape")
    return f"  {where}: " + "; ".join(parts)


def _text(report: ScanReport) -> str:
    subject_by_id = {subject.id: subject for subject in report.subjects}
    lines = [
        "ConductAI local scan",
        "",
        f"Status: {report.status.value}",
        f"Agent configuration locations detected: {len(report.subjects)}",
        f"Findings: {len(report.findings)}",
        "",
        "Assessment summary:",
        *(f"  {line}" for line in summary_lines(report)),
        "",
    ]
    if report.subjects:
        lines.append("Configuration evidence:")
        for subject in report.subjects:
            lines.append(
                f"  {subject.framework}: {subject.configuration_status.value}; "
                f"runtime: {subject.runtime_status.replace('_', ' ')}; "
                f"version: {subject.version_status.replace('_', ' ')}"
            )
            if subject.home_variable:
                lines.append(f"    home: set by {subject.home_variable}")
            lines.extend(
                f"    {surface.surface}: installation "
                f"{surface.installation_status.value.replace('_', ' ')}; "
                f"running {surface.runtime_status.replace('_', ' ')}"
                for surface in subject.surfaces
            )
            if subject.cross_scope_duplicate_server_count:
                lines.append(
                    "    MCP names defined in more than one scope: "
                    f"{subject.cross_scope_duplicate_server_count} "
                    f"(documented precedence: {' > '.join(subject.documented_precedence)})"
                )
            lines.extend(
                f"    {scope_label(source.scope)} / {source_display(subject, source.scope, source.source)}: {source.status.value}"
                for source in subject.configuration_sources
            )
        lines.append("")
    if report.mcp_servers:
        lines.append(
            "MCP server inventory (from configuration; servers were not started or contacted, so offered tools are not assessed):"
        )
        lines.extend(
            _server_line(server, subject_by_id.get(server.subject_id))
            for server in report.mcp_servers
        )
        lines.append("")
    lines.extend(authority_lines(report))
    for finding in report.findings:
        where = location(subject_by_id.get(finding.subject_id), finding.scope, finding.source)
        if finding.server_index is not None:
            where += f" / MCP entry {finding.server_index}"
        lines.extend(
            [
                f"[{finding.severity.value}] {finding.rule_id.value}: {finding.title}",
                f"  {where}",
                f"  Recommendation: {finding.remediation}",
            ]
        )
        if finding.evidence:
            evidence = ", ".join(f"{key}={value}" for key, value in finding.evidence.items())
            lines.append(f"  Evidence: {evidence}")
        if finding.limitation:
            lines.append(f"  Limits: {finding.limitation}")
        lines.extend(f"  {line}" for line in finding_detail_lines(finding))
        lines.append("")
    if report.issues:
        lines.append("Incomplete coverage — these areas were not assessed:")
        lines.extend(
            f"  {location(subject_by_id.get(issue.subject_id), issue.scope, issue.source, issue.subject_id)}: {issue.code.value}"
            for issue in report.issues
        )
        lines.append("")
    if not report.findings:
        lines.append(no_findings_line(report))
    lines.extend(
        [
            "",
            "Optional next step: connect an account and review protection.",
            "These commands use the network and may change configuration when you choose to run setup.",
            "Your local report is not uploaded or attached to an account by these instructions.",
        ]
    )
    for step in protection_steps(report)[:ACCOUNT_STEP_COUNT]:
        lines.extend([f"  {step['command']}", f"    {step['description']}"])
    lines.extend(tool_step_lines(report))
    lines.extend(
        [
            "",
            "Coverage and privacy:",
            *(f"  {limitation}" for limitation in report.limitations),
        ]
    )
    return "\n".join(lines)


def _render(report: ScanReport, output_format: str) -> None:
    if output_format == "json":
        payload = report.to_dict()
        payload["protection_guidance"] = protection_steps(report)
        print(json.dumps(payload, indent=2))
    elif output_format == "markdown":
        print(markdown_report(report, protection_steps(report)))
    else:
        print(_text(report))


def main(argv: list[str] | None = None) -> int:
    parser = ScanParser(
        prog="conduct scan",
        description="Inspect supported local AI/MCP configuration without an account or network access. "
        "Dashboard sync is a separate opt-in: conduct scan sync --help.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Report format (default: text); markdown is a shareable human report",
    )
    parser.add_argument(
        "--project",
        type=Path,
        help="Also inspect MCP configuration in this explicitly selected project",
    )
    parser.add_argument(
        "--fail-on-findings",
        action="store_true",
        help="Exit 1 for findings; incomplete scans always exit 2",
    )
    parser.add_argument(
        "--fail-on",
        choices=SEVERITY_CHOICES,
        help="Exit 1 only for findings at or above this severity (implies failing on findings)",
    )
    parser.add_argument(
        "--ignore-rule",
        action="append",
        default=[],
        type=rule_id,
        metavar="RULE",
        help="Do not fail on this rule ID (repeatable); findings are still reported",
    )
    parser.add_argument(
        "--schema",
        action="store_true",
        help="Print the bundled JSON Schema for --format json reports and exit",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Write safe structured lifecycle diagnostics to stderr",
    )
    args = parser.parse_args(argv)
    if args.schema:
        print(report_schema_text(), end="")
        return EXIT_SUCCESS
    scan_id = str(uuid4())
    if args.verbose:
        _event(EVENT_STARTED, scan_id)
    try:
        report = scan(args.project, scan_id)
    except Exception:  # noqa: BLE001 — final privacy boundary; emit only allowlisted report/metadata
        # Never expose exception text, traceback, user paths or configuration values.
        report = ScanReport(
            scan_id, timestamp(), completed_at=timestamp(), status=ScanStatus.FAILED
        )
        report.issues.append(
            ScanIssue(IssueCode.SCAN_FAILED, "scan", "local configuration", "local")
        )
        assess(report)
        _event(EVENT_FAILED, scan_id, "error", report.status.value)
        _render(report, args.format)
        raise SystemExit(EXIT_INCOMPLETE) from None
    if args.verbose or report.status != ScanStatus.COMPLETE:
        _event(
            EVENT_COMPLETED,
            scan_id,
            "info" if report.status == ScanStatus.COMPLETE else "warning",
            report.status.value,
        )
    _render(report, args.format)
    if report.status != ScanStatus.COMPLETE:
        return EXIT_INCOMPLETE
    minimum = threshold(args.fail_on, args.fail_on_findings)
    failing = gating_findings(report.findings, minimum, args.ignore_rule)
    return EXIT_FINDINGS if failing else EXIT_SUCCESS
