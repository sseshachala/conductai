"""Read supported configuration through the existing declarative tool adapters."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from conduct_cli.config_documents import read_document
from conduct_cli.tool_adapters import ADAPTERS, ConfigSource, ToolAdapter

from .constants import (
    MAX_SERVERS_PER_SOURCE,
    RULE_DETAILS,
    SOURCE_SIBLING_LABEL,
    IssueCode,
    Rule,
    ScanStatus,
)
from .models import Finding, ScanIssue, ScanReport, Subject
from .rules import agent_rules, server_rules


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _add_findings(
    report: ScanReport,
    rules: set[Rule],
    subject: Subject,
    label: str,
    scope: str,
    server_index: int | None = None,
) -> None:
    for rule in sorted(rules):
        severity, title, remediation = RULE_DETAILS[rule]
        report.findings.append(
            Finding(
                rule,
                severity,
                title,
                remediation,
                subject.id,
                label,
                scope,
                server_index,
            )
        )


def _scan_document(
    report: ScanReport, subject: Subject, source: ConfigSource, label: str
) -> None:
    document = read_document(source.path)
    subject.configuration_count += 1
    _add_findings(
        report, agent_rules(subject.framework, document), subject, label, source.scope
    )
    servers = document.get(source.key, {})
    if not isinstance(servers, dict):
        report.issues.append(
            ScanIssue(IssueCode.INVALID_SERVER_MAP, subject.id, label, source.scope)
        )
        return
    if len(servers) > MAX_SERVERS_PER_SOURCE:
        report.issues.append(
            ScanIssue(IssueCode.SERVER_LIMIT_EXCEEDED, subject.id, label, source.scope)
        )
    for index, entry in enumerate(servers.values(), start=1):
        if index > MAX_SERVERS_PER_SOURCE:
            break
        subject.mcp_server_count += 1
        if not isinstance(entry, dict):
            report.issues.append(
                ScanIssue(
                    IssueCode.INVALID_SERVER_ENTRY, subject.id, label, source.scope
                )
            )
            continue
        # Disabled references remain untested; their stored credentials still warrant review.
        try:
            rules = server_rules(entry)
        except (TypeError, ValueError, AttributeError, RecursionError):
            report.issues.append(
                ScanIssue(
                    IssueCode.INVALID_SERVER_ENTRY, subject.id, label, source.scope
                )
            )
            continue
        _add_findings(report, rules, subject, label, source.scope, index)


def _scan_tool(
    report: ScanReport, tool: str, adapter: ToolAdapter, project: Path | None
) -> None:
    subject = Subject(f"agent-{len(report.subjects) + 1}", tool)
    detected = adapter.root().exists()
    try:
        sources = adapter.mcp_sources(project)
    except ValueError:
        # A rejected project source must not prevent reading independent user sources.
        sources = adapter.mcp_sources()
        report.issues.append(
            ScanIssue(
                IssueCode.PATH_OUTSIDE_SCOPE,
                subject.id,
                "project configuration",
                "project",
            )
        )
        detected = True
    descriptors = [
        descriptor
        for descriptor in adapter.sources
        if descriptor[0] != "project" or project is not None
    ]
    if len(sources) != len(descriptors):
        descriptors = [
            descriptor for descriptor in adapter.sources if descriptor[0] != "project"
        ]
    for descriptor, source in zip(descriptors, sources):
        anchor, filename, _, _ = descriptor
        label = SOURCE_SIBLING_LABEL if anchor == "root-sibling" else filename
        try:
            # lstat recognises broken symlinks as unreadable rather than absent/clean.
            try:
                source.path.lstat()
            except FileNotFoundError:
                continue
            detected = True
            boundary = (
                project
                if anchor == "project"
                else adapter.root().parent
                if anchor == "root-sibling"
                else adapter.root()
            )
            try:
                source.path.resolve(strict=True).relative_to(
                    boundary.resolve(strict=True)
                )
            except ValueError:
                report.issues.append(
                    ScanIssue(
                        IssueCode.PATH_OUTSIDE_SCOPE, subject.id, label, source.scope
                    )
                )
                continue
            _scan_document(report, subject, source, label)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            detected = True
            report.issues.append(
                ScanIssue(IssueCode.CONFIG_UNREADABLE, subject.id, label, source.scope)
            )
    if detected:
        report.subjects.append(subject)


def scan(project: Path | None = None, scan_id: str | None = None) -> ScanReport:
    report = ScanReport(
        scan_id or str(uuid4()), timestamp(), project_included=project is not None
    )
    if project is not None:
        try:
            if not project.is_dir():
                raise ValueError("Project unavailable")
        except (OSError, ValueError):
            report.issues.append(
                ScanIssue(
                    IssueCode.PROJECT_UNAVAILABLE,
                    "scan",
                    "project configuration",
                    "project",
                )
            )
            project = None
    for tool, adapter in ADAPTERS.items():
        try:
            _scan_tool(report, tool, adapter, project)
        except (OSError, ValueError, TypeError, RuntimeError):
            report.issues.append(
                ScanIssue(
                    IssueCode.CONFIG_UNREADABLE, tool, "tool configuration", "user"
                )
            )
    if report.issues:
        report.status = ScanStatus.PARTIAL
    report.completed_at = timestamp()
    return report
