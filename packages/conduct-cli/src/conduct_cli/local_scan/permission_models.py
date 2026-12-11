"""Report contracts for declared tool authority: enums, counts and IDs, never names."""

from __future__ import annotations

from dataclasses import dataclass, field

from .constants import Rule
from .permission_constants import (
    BASIS,
    ApprovalMode,
    Assessment,
    AuthorityLevel,
    Confidence,
    Control,
    Grant,
    Recommendation,
    RiskCategory,
    ToolScope,
    Unknown,
)


@dataclass
class ServerAuthority:
    """Declared authority for one ``mcp_servers`` record (joined by ``server_id``)."""

    server_id: str
    subject_id: str
    framework: str
    assessment: Assessment = Assessment.UNKNOWN
    grant: Grant = Grant.NOT_ASSESSED
    tool_scope: ToolScope = ToolScope.NOT_ASSESSED
    allowed_count: int | None = None
    denied_count: int | None = None
    ask_count: int | None = None
    runs_without_approval: bool | None = None
    high_risk_categories: list[RiskCategory] = field(default_factory=list)
    category_confidence: Confidence | None = None
    unclassified_allowed_count: int | None = None
    controls: list[Control] = field(default_factory=list)
    unknowns: list[Unknown] = field(default_factory=list)
    recommendations: list[Recommendation] = field(default_factory=list)
    rule_ids: list[Rule] = field(default_factory=list)


@dataclass
class ClientAuthority:
    """Aggregate authority per scanned client subject."""

    subject_id: str
    framework: str
    authority_level: AuthorityLevel = AuthorityLevel.NO_EFFECTIVE_SERVERS
    approval_mode: ApprovalMode = ApprovalMode.NOT_ASSESSED
    approval_mode_confidence: Confidence | None = None
    cross_server_wildcard_allow: bool | None = None
    servers_total: int = 0
    servers_effective: int = 0
    servers_unknown: int = 0
    servers_all_tools: int = 0
    servers_no_allowlist: int = 0
    high_risk_categories_without_approval: list[RiskCategory] = field(default_factory=list)
    unknowns: list[Unknown] = field(default_factory=list)
    recommendations: list[Recommendation] = field(default_factory=list)
    rule_ids: list[Rule] = field(default_factory=list)


@dataclass
class ToolAuthority:
    basis: str = BASIS
    clients: list[ClientAuthority] = field(default_factory=list)
    servers: list[ServerAuthority] = field(default_factory=list)
