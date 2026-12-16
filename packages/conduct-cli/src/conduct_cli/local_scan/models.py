"""Allowlisted, scan-scoped report contracts with no raw configuration fields."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .inventory_constants import (
    AuthEvidence,
    CommandLocation,
    DisabledSource,
    EndpointSource,
    EvidenceStatus,
    HostKind,
    PermissionSource,
    PermissionStatus,
    Transport,
    TransportEvidence,
)
from .finding_constants import (
    ASSESSMENT_BASIS,
    ASSESSMENT_STATEMENT,
    CoverageGap,
    ConfidenceBasis,
    FindingConfidence,
)
from .permission_models import ToolAuthority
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
class FindingFix:
    """Manual remediation; ``conduct scan`` never applies it (``automatic`` is always false)."""

    steps: list[str] = field(default_factory=list)
    docs_url: str = ""
    automatic: bool = False
    guard_command: str | None = None
    guard_note: str | None = None
    # Supported Guard setup and verification guide; set only with ``guard_command``.
    guard_docs_url: str | None = None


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
    # Links MCP findings to their inventory record; evidence uses fixed vocabularies only.
    mcp_server_id: str | None = None
    evidence: dict[str, object] = field(default_factory=dict)
    limitation: str | None = None
    # Filled by assessment.assess() for every finding (#2695).
    rule_version: int | None = None
    ruleset_version: str = RULESET_VERSION
    confidence: FindingConfidence | None = None
    confidence_basis: ConfidenceBasis | None = None
    fix: FindingFix | None = None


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
class EndpointShape:
    """Endpoint structure only: no host, path, query or user information values."""

    source: EndpointSource
    scheme: str
    host_kind: HostKind
    port_declared: bool = False
    path_present: bool = False
    query_present: bool = False
    userinfo_present: bool = False


@dataclass
class ToolPermissions:
    """Declared allow/deny settings; the server's actual tools are never enumerated."""

    status: PermissionStatus = PermissionStatus.NOT_ASSESSED
    source: PermissionSource | None = None
    allowed_tools: list[str] | None = None
    denied_tools: list[str] | None = None
    ask_tools: list[str] | None = None
    allows_all_tools: bool | None = None


@dataclass
class McpServer:
    """One configured MCP reference per client, scope and source; values withheld."""

    id: str
    reference_group: str
    subject_id: str
    framework: str
    source: str
    scope: str
    server_index: int
    evidence_status: EvidenceStatus = EvidenceStatus.OBSERVED
    transport: Transport = Transport.UNKNOWN
    transport_evidence: TransportEvidence = TransportEvidence.NOT_ASSESSED
    launcher: str | None = None
    command_location: CommandLocation | None = None
    argument_count: int | None = None
    package_version_pinned: bool | None = None
    endpoints: list[EndpointShape] = field(default_factory=list)
    auth_evidence: list[AuthEvidence] = field(default_factory=list)
    tool_permissions: ToolPermissions = field(default_factory=ToolPermissions)
    tools_status: str = NOT_ASSESSED
    disabled: bool = False
    disabled_source: DisabledSource | None = None
    overridden_by_scope: str | None = None
    conduct_managed: bool = False
    runtime_status: str = NOT_ASSESSED


@dataclass
class ClientPosture:
    """Per-client finding counts and coverage; deliberately not a score."""

    subject_id: str
    framework: str
    coverage: ScanStatus = ScanStatus.COMPLETE
    configuration_status: ConfigurationStatus = ConfigurationStatus.ROOT_ONLY
    mcp_server_count: int = 0
    finding_count: int = 0
    highest_severity: Severity | None = None
    by_severity: dict[str, int] = field(default_factory=dict)
    conduct_entry_configured: bool = False
    protection_status: str = PROTECTION_UNVERIFIED


@dataclass
class Assessment:
    basis: str = ASSESSMENT_BASIS
    coverage: ScanStatus = ScanStatus.COMPLETE
    coverage_issues: dict[str, int] = field(default_factory=dict)
    not_assessed: list[CoverageGap] = field(default_factory=lambda: list(CoverageGap))
    finding_count: int = 0
    by_severity: dict[str, int] = field(default_factory=dict)
    by_confidence: dict[str, int] = field(default_factory=dict)
    by_rule: dict[str, int] = field(default_factory=dict)
    clients: list[ClientPosture] = field(default_factory=list)
    statement: str = ASSESSMENT_STATEMENT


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
    mcp_servers: list[McpServer] = field(default_factory=list)
    tool_authority: ToolAuthority = field(default_factory=ToolAuthority)
    issues: list[ScanIssue] = field(default_factory=list)
    limitations: tuple[str, ...] = LIMITATIONS
    assessment: Assessment | None = None

    def to_dict(self) -> dict:
        return asdict(self)
