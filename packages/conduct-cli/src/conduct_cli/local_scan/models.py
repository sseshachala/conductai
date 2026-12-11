"""Allowlisted, scan-scoped report contracts with no raw configuration fields."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .constants import (
    LIMITATIONS,
    NOT_ASSESSED,
    PROTECTION_UNVERIFIED,
    RULESET_VERSION,
    SCHEMA_VERSION,
    ConfigurationStatus,
    HomeLocation,
    InstallationStatus,
    IssueCode,
    Rule,
    ScanStatus,
    Severity,
    SourceStatus,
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
class ConfigurationSource:
    source: str
    scope: str
    status: SourceStatus = SourceStatus.MISSING


@dataclass
class SurfaceEvidence:
    """A catalog client surface: its id is the stable, non-identifying runtime key."""

    surface: str
    installation_status: InstallationStatus = InstallationStatus.NOT_ASSESSED
    runtime_status: str = NOT_ASSESSED


@dataclass
class Subject:
    id: str
    framework: str
    configuration_count: int = 0
    mcp_server_count: int = 0
    protection_status: str = PROTECTION_UNVERIFIED
    configuration_status: ConfigurationStatus = ConfigurationStatus.ROOT_ONLY
    runtime_status: str = NOT_ASSESSED
    version_status: str = NOT_ASSESSED
    effective_configuration_status: str = NOT_ASSESSED
    home_location: HomeLocation = HomeLocation.DEFAULT
    home_variable: str | None = None
    surfaces: list[SurfaceEvidence] = field(default_factory=list)
    documented_precedence: list[str] = field(default_factory=list)
    cross_scope_duplicate_server_count: int = 0
    configuration_sources: list[ConfigurationSource] = field(default_factory=list)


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
