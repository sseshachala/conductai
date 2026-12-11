"""Declared tool permissions and excessive authority, from configuration alone.

Inputs are the parsed documents and the passive ``mcp_servers`` inventory. Servers are
never started and their tools are never listed, so authority is what configuration
declares, not what a server offers. ``not_assessed`` permissions stay unknown: they are
neither counted as permissive nor as safe. Risk categories come from configured tool
names and are labelled as a heuristic. Output carries enums, counts and IDs only.
"""

from __future__ import annotations

import re

from .constants import Rule
from .inventory_constants import (
    CLAUDE_RULE_PREFIX,
    CLAUDE_TOOL,
    REDACTED,
    WILDCARD_TOOL,
    EvidenceStatus,
    PermissionSource,
    PermissionStatus,
)
from .models import Finding, McpServer, ScanReport, Subject
from .permission_constants import (
    CLAUDE_AUTO_APPROVE_MODES,
    CLAUDE_MODE_FIELD,
    CLAUDE_PROMPT_MODES,
    CODEX_APPROVAL_FIELD,
    CODEX_AUTO_APPROVE_POLICIES,
    CODEX_PROMPT_POLICIES,
    COMMAND_OBJECTS,
    COMMAND_TOKENS,
    COMMAND_VERBS,
    FETCH_OBJECTS,
    FETCH_VERB,
    FILE_OBJECTS,
    NETWORK_TOKENS,
    NO_LIST_EXPOSES_ALL,
    PERMISSION_RULE_DETAILS,
    STANDALONE_COMMAND_NAMES,
    WRITE_TOKENS,
    WRITE_VERBS,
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
from .permission_models import ClientAuthority, ServerAuthority

CODEX_TOOL = "codex"
# More permissive or less certain declarations win when sources disagree.
MODE_RANK = {
    ApprovalMode.AUTO_APPROVE: 0,
    ApprovalMode.NOT_ASSESSED: 1,
    ApprovalMode.PROMPTS: 2,
    ApprovalMode.NOT_DECLARED: 3,
}
BROAD_RULES = frozenset(
    {Rule.ALL_TOOLS_PRE_APPROVED, Rule.CROSS_SERVER_WILDCARD, Rule.HIGH_RISK_TOOLS_UNAPPROVED}
)


def name_tokens(name: str) -> tuple[str, ...]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return tuple(part for part in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if part)


def risk_categories(name: str) -> set[RiskCategory]:
    """Conservative name heuristic; wildcards and redacted names are never classified."""
    if name in (WILDCARD_TOOL, REDACTED):
        return set()
    parts = name_tokens(name)
    words = set(parts)
    found: set[RiskCategory] = set()
    if (
        words & COMMAND_TOKENS
        or (words & COMMAND_VERBS and words & COMMAND_OBJECTS)
        or parts in STANDALONE_COMMAND_NAMES
    ):
        found.add(RiskCategory.COMMAND_EXECUTION)
    if words & WRITE_TOKENS or (words & WRITE_VERBS and words & FILE_OBJECTS):
        found.add(RiskCategory.FILESYSTEM_WRITE)
    if words & NETWORK_TOKENS or (
        FETCH_VERB in words and (parts == (FETCH_VERB,) or words & FETCH_OBJECTS)
    ):
        found.add(RiskCategory.NETWORK_ACCESS)
    return found


def _mode_of(framework: str, document: dict) -> ApprovalMode | None:
    if framework == CLAUDE_TOOL:
        permissions = document.get("permissions")
        if not isinstance(permissions, dict) or CLAUDE_MODE_FIELD not in permissions:
            return None
        value, auto, prompts = permissions[CLAUDE_MODE_FIELD], CLAUDE_AUTO_APPROVE_MODES, CLAUDE_PROMPT_MODES
    elif framework == CODEX_TOOL:
        if CODEX_APPROVAL_FIELD not in document:
            return None
        value, auto, prompts = document[CODEX_APPROVAL_FIELD], CODEX_AUTO_APPROVE_POLICIES, CODEX_PROMPT_POLICIES
    else:
        return None
    if not isinstance(value, str):
        return ApprovalMode.NOT_ASSESSED
    if value in auto:
        return ApprovalMode.AUTO_APPROVE
    return ApprovalMode.PROMPTS if value in prompts else ApprovalMode.NOT_ASSESSED


def approval_mode(framework: str, documents: list) -> tuple[ApprovalMode, tuple | None]:
    """Most permissive declared approval mode and the (source, scope) declaring it."""
    if framework not in (CLAUDE_TOOL, CODEX_TOOL):
        return ApprovalMode.NOT_ASSESSED, None
    best, location = ApprovalMode.NOT_DECLARED, None
    for label, scope, _, document in documents:
        mode = _mode_of(framework, document) if isinstance(document, dict) else None
        if mode is not None and MODE_RANK[mode] < MODE_RANK[best]:
            best, location = mode, (label, scope)
    return best, location


def cross_server_wildcard(framework: str, documents: list) -> tuple[bool | None, tuple | None]:
    """Claude Code allow rules such as ``mcp__*`` that name no single server."""
    if framework != CLAUDE_TOOL:
        return None, None
    for label, scope, _, document in documents:
        permissions = document.get("permissions") if isinstance(document, dict) else None
        rules = permissions.get("allow") if isinstance(permissions, dict) else None
        if not isinstance(rules, list):
            continue
        for rule in rules:
            if isinstance(rule, str) and rule.startswith(CLAUDE_RULE_PREFIX):
                server = rule[len(CLAUDE_RULE_PREFIX):].partition("__")[0]
                if not server or WILDCARD_TOOL in server:
                    return True, (label, scope)
    return False, None


def _effective(record: McpServer) -> bool:
    return not record.disabled and record.overridden_by_scope is None


def _without(values: list | None, *removed: list | None) -> list[str]:
    excluded = {name for group in removed for name in group or ()}
    return [name for name in values or () if name not in excluded]


def analyze_server(record: McpServer, mode: ApprovalMode) -> ServerAuthority:
    result = ServerAuthority(record.id, record.subject_id, record.framework)
    result.unknowns.append(Unknown.TOOLS_OFFERED)
    if record.evidence_status != EvidenceStatus.OBSERVED:
        result.unknowns.append(Unknown.INVALID_ENTRY)
        return result
    if record.disabled:
        result.controls.append(Control.DISABLED)
    if record.overridden_by_scope:
        result.controls.append(Control.DOCUMENTED_OVERRIDE)
    effective = _effective(record)
    permissions = record.tool_permissions
    if permissions.status == PermissionStatus.NOT_ASSESSED:
        result.assessment = Assessment.UNKNOWN if effective else Assessment.NOT_EFFECTIVE
        result.unknowns.append(Unknown.PERMISSIONS)
        if record.framework == CLAUDE_TOOL:
            result.unknowns.append(Unknown.OTHER_SETTINGS_SCOPES)
            result.recommendations.append(Recommendation.REVIEW_UNREAD_PERMISSION_SCOPES)
        return result
    result.assessment = Assessment.ASSESSED if effective else Assessment.NOT_EFFECTIVE
    pre_approved = permissions.source == PermissionSource.CLIENT_SETTINGS
    result.grant = Grant.PRE_APPROVED if pre_approved else Grant.EXPOSED
    allowed, denied, ask = permissions.allowed_tools, permissions.denied_tools, permissions.ask_tools
    result.allowed_count = len(allowed) if allowed is not None else (0 if pre_approved else None)
    result.denied_count = len(denied or ())
    result.ask_count = len(ask or ()) if pre_approved else None
    if denied:
        result.controls.append(Control.DENY_RULES)
    if ask:
        result.controls.append(Control.ASK_RULES)
    if permissions.allows_all_tools:
        result.tool_scope = ToolScope.ALL_TOOLS
    elif allowed is not None or pre_approved:
        result.tool_scope = ToolScope.LISTED_TOOLS
        result.controls.append(Control.LISTED_ALLOWLIST)
    else:
        result.tool_scope = ToolScope.NO_ALLOWLIST
    if pre_approved:
        unapproved = _without(allowed, ask, denied)
    elif mode == ApprovalMode.AUTO_APPROVE:
        unapproved = _without(allowed, denied)
    else:
        unapproved = []
    if mode == ApprovalMode.AUTO_APPROVE or unapproved:
        result.runs_without_approval = True
    elif mode == ApprovalMode.PROMPTS:
        result.runs_without_approval = False
    named = [name for name in unapproved if name not in (WILDCARD_TOOL, REDACTED)]
    categories: set[RiskCategory] = set()
    unclassified = 0
    for name in named:
        found = risk_categories(name)
        categories |= found
        unclassified += not found
    if named:
        result.category_confidence = Confidence.NAME_HEURISTIC
        result.unclassified_allowed_count = unclassified + len(unapproved) - len(named)
    result.high_risk_categories = sorted(categories, key=lambda item: item.value)
    if not effective:
        return result
    if pre_approved and permissions.allows_all_tools and not denied and not ask:
        result.rule_ids.append(Rule.ALL_TOOLS_PRE_APPROVED)
        result.recommendations.append(Recommendation.LIST_TOOLS_INSTEAD_OF_WILDCARD)
    if result.high_risk_categories:
        result.rule_ids.append(Rule.HIGH_RISK_TOOLS_UNAPPROVED)
        result.recommendations.append(Recommendation.REQUIRE_APPROVAL_FOR_HIGH_RISK_TOOLS)
    if result.tool_scope == ToolScope.NO_ALLOWLIST and record.framework in NO_LIST_EXPOSES_ALL:
        result.recommendations.append(Recommendation.DECLARE_TOOL_RESTRICTION)
    return result


def _unrestricted(server: ServerAuthority) -> bool:
    return server.assessment == Assessment.ASSESSED and (
        server.tool_scope == ToolScope.ALL_TOOLS
        or (server.tool_scope == ToolScope.NO_ALLOWLIST and server.framework in NO_LIST_EXPOSES_ALL)
    )


def _finding(rule: Rule, subject_id: str, source: str, scope: str, index: int | None = None) -> Finding:
    severity, title, remediation = PERMISSION_RULE_DETAILS[rule]
    return Finding(rule, severity, title, remediation, subject_id, source, scope, index)


def _level(client: ClientAuthority, servers: list[ServerAuthority]) -> AuthorityLevel:
    rules = set(client.rule_ids).union(*(server.rule_ids for server in servers))
    if Rule.EXCESSIVE_AUTHORITY in rules:
        return AuthorityLevel.EXCESSIVE
    if rules & BROAD_RULES:
        return AuthorityLevel.BROAD
    if any(_unrestricted(server) for server in servers):
        return AuthorityLevel.NOT_RESTRICTED
    if client.servers_unknown:
        return AuthorityLevel.UNKNOWN
    if client.servers_effective:
        return AuthorityLevel.SCOPED
    return AuthorityLevel.NO_EFFECTIVE_SERVERS


def analyze(report: ScanReport, subject: Subject, documents: list, records: list[McpServer]) -> None:
    """Append per-server and per-client authority, plus PERM findings, to the report."""
    framework = subject.framework
    mode, mode_location = approval_mode(framework, documents)
    wildcard, wildcard_location = cross_server_wildcard(framework, documents)
    by_id = {record.id: record for record in records}
    servers = [analyze_server(record, mode) for record in records]
    client = ClientAuthority(subject.id, framework, approval_mode=mode)
    client.approval_mode_confidence = (
        Confidence.DECLARED if mode in (ApprovalMode.AUTO_APPROVE, ApprovalMode.PROMPTS) else None
    )
    client.cross_server_wildcard_allow = wildcard
    if mode == ApprovalMode.NOT_ASSESSED:
        client.unknowns.append(Unknown.APPROVAL_MODE)
    if framework == CLAUDE_TOOL:
        client.unknowns.append(Unknown.OTHER_SETTINGS_SCOPES)
    client.servers_total = len(servers)
    effective = [server for server in servers if server.assessment != Assessment.NOT_EFFECTIVE]
    client.servers_effective = len(effective)
    client.servers_unknown = sum(server.assessment == Assessment.UNKNOWN for server in servers)
    assessed = [server for server in effective if server.assessment == Assessment.ASSESSED]
    client.servers_all_tools = sum(server.tool_scope == ToolScope.ALL_TOOLS for server in assessed)
    client.servers_no_allowlist = sum(server.tool_scope == ToolScope.NO_ALLOWLIST for server in assessed)
    categories = {category for server in assessed for category in server.high_risk_categories}
    client.high_risk_categories_without_approval = sorted(categories, key=lambda item: item.value)
    for server in servers:
        record = by_id[server.server_id]
        report.findings.extend(
            _finding(rule, subject.id, record.source, record.scope, record.server_index)
            for rule in server.rule_ids
        )
    if wildcard and wildcard_location:
        client.rule_ids.append(Rule.CROSS_SERVER_WILDCARD)
        client.recommendations.append(Recommendation.REMOVE_CROSS_SERVER_WILDCARD)
        report.findings.append(_finding(Rule.CROSS_SERVER_WILDCARD, subject.id, *wildcard_location))
    if mode == ApprovalMode.AUTO_APPROVE and mode_location and (
        wildcard or any(_unrestricted(server) for server in assessed)
    ):
        client.rule_ids.append(Rule.EXCESSIVE_AUTHORITY)
        client.recommendations.append(Recommendation.RESTORE_APPROVAL_OR_RESTRICT_TOOLS)
        report.findings.append(_finding(Rule.EXCESSIVE_AUTHORITY, subject.id, *mode_location))
    client.authority_level = _level(client, effective)
    report.tool_authority.clients.append(client)
    report.tool_authority.servers.extend(servers)


def _label(value: str) -> str:
    return value.replace("_", " ")


def authority_lines(report: ScanReport) -> list[str]:
    """Short text section: one line per client, plus servers that carry a PERM rule."""
    authority = report.tool_authority
    if not authority.clients:
        return []
    records = {server.id: server for server in report.mcp_servers}
    lines = [
        "Tool authority (declared in configuration; offered tools not assessed; "
        "categories are a name heuristic):"
    ]
    for client in authority.clients:
        parts = [
            f"authority {_label(client.authority_level.value)}",
            f"approval mode {_label(client.approval_mode.value)}",
            f"{client.servers_effective} of {client.servers_total} servers effective",
            f"{client.servers_unknown} unknown",
            f"{client.servers_all_tools} all tools",
            f"{client.servers_no_allowlist} without allowlist",
        ]
        if client.cross_server_wildcard_allow:
            parts.append("cross-server wildcard allow")
        if client.high_risk_categories_without_approval:
            parts.append(
                "high-risk without approval: "
                + ", ".join(_label(item.value) for item in client.high_risk_categories_without_approval)
            )
        lines.append(f"  {client.framework}: " + "; ".join(parts))
        for server in authority.servers:
            if server.subject_id != client.subject_id or not server.rule_ids:
                continue
            record = records[server.server_id]
            detail = [f"{_label(server.grant.value)} {_label(server.tool_scope.value)}"]
            if server.high_risk_categories:
                detail.append(", ".join(_label(item.value) for item in server.high_risk_categories))
            detail.append("rules " + ", ".join(rule.value for rule in server.rule_ids))
            lines.append(
                f"    {record.scope} / {record.source} / MCP entry {record.server_index}: "
                + "; ".join(detail)
            )
    lines.append("")
    return lines
