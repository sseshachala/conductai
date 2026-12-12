"""Read supported configuration through the existing declarative tool adapters."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
from uuid import uuid4

from conduct_cli.config_documents import read_document
from conduct_cli.tool_adapters import ADAPTERS, ConfigSource, ToolAdapter

from .constants import (
    MAX_SERVERS_PER_SOURCE,
    RULE_DETAILS,
    SOURCE_SIBLING_LABEL,
    ConfigurationStatus,
    IssueCode,
    Rule,
    ScanStatus,
    SourceStatus,
)
from .assessment import assess
from .discovery import count_cross_scope_duplicates, describe
from .mcp_config_rules import config_findings, link_findings
from .mcp_inventory import build_inventory
from .permission_analysis import analyze as analyze_permissions
from .models import ConfigurationSource, Finding, ScanIssue, ScanReport, Subject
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
    report: ScanReport,
    subject: Subject,
    source: ConfigSource,
    label: str,
    names: set[str],
    documents: list,
) -> SourceStatus:
    issue_count = len(report.issues)
    document = read_document(source.path)
    documents.append((label, source.scope, source.key, document))
    subject.configuration_count += 1
    _add_findings(
        report, agent_rules(subject.framework, document), subject, label, source.scope
    )
    servers = document.get(source.key, {})
    if not isinstance(servers, dict):
        report.issues.append(
            ScanIssue(IssueCode.INVALID_SERVER_MAP, subject.id, label, source.scope)
        )
        return SourceStatus.INVALID
    if len(servers) > MAX_SERVERS_PER_SOURCE:
        report.issues.append(
            ScanIssue(IssueCode.SERVER_LIMIT_EXCEEDED, subject.id, label, source.scope)
        )
    for index, (name, entry) in enumerate(servers.items(), start=1):
        if index > MAX_SERVERS_PER_SOURCE:
            break
        subject.mcp_server_count += 1
        names.add(str(name))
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
    # Entry-level problems leave the rest of the source assessed, but not all of it.
    return (
        SourceStatus.PARTIAL
        if len(report.issues) > issue_count
        else SourceStatus.PARSED
    )


def _inventory(report: ScanReport, subject: Subject, documents: list) -> None:
    """Attach per-server records; inventory-only shape errors make the source partial."""
    records, malformed = build_inventory(subject.id, subject.framework, documents)
    report.mcp_servers.extend(records)
    report.findings.extend(config_findings(records, documents))
    if documents:
        analyze_permissions(report, subject, documents, records)
    link_findings(report.findings, records)
    for label, scope in malformed:
        report.issues.append(
            ScanIssue(IssueCode.INVALID_SERVER_ENTRY, subject.id, label, scope)
        )
        for evidence in subject.configuration_sources:
            if (
                (evidence.source, evidence.scope) == (label, scope)
                and evidence.status == SourceStatus.PARSED
            ):
                evidence.status = SourceStatus.PARTIAL


def _scan_tool(
    report: ScanReport, tool: str, adapter: ToolAdapter, project: Path | None
) -> None:
    subject = Subject(f"agent-{len(report.subjects) + 1}", tool)
    describe(subject, tool, adapter)
    detected = adapter.root().exists()
    if sys.platform not in adapter.platforms:
        if detected:
            subject.configuration_status = ConfigurationStatus.INCOMPLETE
            report.subjects.append(subject)
        report.issues.append(
            ScanIssue(
                IssueCode.UNSUPPORTED_PLATFORM,
                subject.id if detected else tool,
                "tool configuration",
                "user",
            )
        )
        return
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
        for anchor, filename, scope, _ in adapter.sources:
            if anchor == "project":
                subject.configuration_sources.append(
                    ConfigurationSource(filename, scope, SourceStatus.OUTSIDE_SCOPE)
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
    names_by_source: list[set[str]] = []
    documents: list = []
    for descriptor, source in zip(descriptors, sources):
        anchor, filename, _, _ = descriptor
        label = SOURCE_SIBLING_LABEL if anchor == "root-sibling" else filename
        evidence = ConfigurationSource(label, source.scope)
        subject.configuration_sources.append(evidence)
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
                evidence.status = SourceStatus.OUTSIDE_SCOPE
                report.issues.append(
                    ScanIssue(
                        IssueCode.PATH_OUTSIDE_SCOPE, subject.id, label, source.scope
                    )
                )
                continue
            names: set[str] = set()
            evidence.status = _scan_document(
                report, subject, source, label, names, documents
            )
            names_by_source.append(names)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError) as error:
            detected = True
            # Access failures are unreadable; parse, encoding, shape and size failures are invalid.
            evidence.status = (
                SourceStatus.UNREADABLE
                if isinstance(error, OSError)
                else SourceStatus.INVALID
            )
            report.issues.append(
                ScanIssue(IssueCode.CONFIG_UNREADABLE, subject.id, label, source.scope)
            )
    subject.cross_scope_duplicate_server_count = count_cross_scope_duplicates(
        names_by_source
    )
    _inventory(report, subject, documents)
    if detected:
        if any(
            source.status not in (SourceStatus.MISSING, SourceStatus.PARSED)
            for source in subject.configuration_sources
        ):
            subject.configuration_status = ConfigurationStatus.INCOMPLETE
        elif subject.configuration_count:
            subject.configuration_status = ConfigurationStatus.DETECTED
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
    return assess(report)
