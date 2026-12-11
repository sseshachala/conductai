"""Allowlisted, scan-scoped report contracts with no raw configuration fields."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .constants import (
    LIMITATIONS,
    PROTECTION_UNVERIFIED,
    RULESET_VERSION,
    SCHEMA_VERSION,
    IssueCode,
    Rule,
    ScanStatus,
    Severity,
)


@dataclass
class Finding:
    rule_id: Rule
    severity: Severity
    title: str
    remediation: str
    subject_id: str
    source: str
    scope: str
    server_index: int | None = None


@dataclass
class ScanIssue:
    code: IssueCode
    subject_id: str
    source: str
    scope: str


@dataclass
class Subject:
    id: str
    framework: str
    configuration_count: int = 0
    mcp_server_count: int = 0
    protection_status: str = PROTECTION_UNVERIFIED


@dataclass
class ScanReport:
    scan_id: str
    started_at: str
    completed_at: str = ""
    schema_version: int = SCHEMA_VERSION
    ruleset_version: str = RULESET_VERSION
    status: ScanStatus = ScanStatus.COMPLETE
    project_included: bool = False
    account_linked: bool = False
    installation_id: str | None = None
    subjects: list[Subject] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    issues: list[ScanIssue] = field(default_factory=list)
    limitations: tuple[str, ...] = LIMITATIONS

    def to_dict(self) -> dict:
        return asdict(self)
