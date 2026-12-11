"""Passive per-server MCP inventory: configuration shape only, never values or execution.

Each record describes what a client's configuration declares about one MCP reference:
transport, command/endpoint shape, the kind of authentication evidence, declared tool
permissions and disabled/precedence state. Server names, commands, arguments, hosts,
paths, environment names and values never leave this module. Servers are never
launched or contacted, so the tools a server actually offers remain ``not_assessed``.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import ntpath
import re
from pathlib import Path
from urllib.parse import urlsplit

from conduct_cli.mcp_client_config import dynamic_entry

from .constants import DOCUMENTED_PRECEDENCE, LOCAL_HOSTS, MAX_SERVERS_PER_SOURCE, Rule
from .inventory_constants import (
    ALLOW_FIELDS,
    CLAUDE_DISABLED_PROJECT_SERVERS,
    CLAUDE_PERMISSION_LISTS,
    CLAUDE_RULE_PREFIX,
    CLAUDE_SETTINGS_SOURCE,
    CLAUDE_TOOL,
    CREDENTIAL_COMMAND_ARGUMENTS,
    CREDENTIAL_COMMAND_FIELDS,
    CREDENTIAL_SHAPES,
    DECLARED_TRANSPORTS,
    DENY_FIELDS,
    DIGEST_LENGTH,
    ENV_FIELDS,
    ENV_REFERENCE_FIELDS,
    HEADER_FIELDS,
    HEADER_REFERENCE_FIELDS,
    HOME_PREFIXES,
    KNOWN_LAUNCHERS,
    MAX_DECLARED_TOOLS,
    PACKAGE_LAUNCHERS,
    PACKAGE_OPTIONS,
    PACKAGE_SUBCOMMANDS,
    PINNED_PACKAGE,
    PROJECT_SCOPE,
    REDACTED,
    REFERENCE_GROUP_PREFIX,
    REMOTE_ARGUMENT_PREFIXES,
    SAFE_TOOL_NAME,
    SERVER_ID_PREFIX,
    URL_FIELDS,
    WILDCARD_TOOL,
    WINDOWS_EXECUTABLE_SUFFIXES,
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
from .models import EndpointShape, McpServer, ToolPermissions
from .rules import literal_value, secret_field, server_rules

# Entry-shape failures specific to inventory fields; the scanner reports them as issues.
ENTRY_ERRORS = (TypeError, ValueError, AttributeError, RecursionError)


def digest(prefix: str, *parts: str) -> str:
    """Stable pseudonymous identifier; the labels it is derived from are not reported."""
    encoded = json.dumps(parts, separators=(",", ":")).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest()[:DIGEST_LENGTH]


def safe_tool_name(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(SAFE_TOOL_NAME, value):
        return REDACTED
    if any(re.search(shape, value) for shape in CREDENTIAL_SHAPES):
        return REDACTED
    return value


def _tool_list(value: object) -> list[str]:
    if not isinstance(value, list):
        raise TypeError("Invalid tool list")
    return [safe_tool_name(item) for item in value[:MAX_DECLARED_TOOLS]]


def _reference(value: object) -> bool:
    """A non-empty value that is a placeholder (for example ``${TOKEN}``), not a literal."""
    return isinstance(value, str) and bool(value.strip()) and not literal_value(value)


def command_location(command: str) -> CommandLocation:
    home = str(Path.home())
    if any(re.match(prefix, command) for prefix in HOME_PREFIXES) or (
        home and command.startswith(home)
    ):
        return CommandLocation.HOME
    if re.match(r"^(?:/|[A-Za-z]:[\\/]|\\\\)", command):
        return CommandLocation.ABSOLUTE
    if "/" in command or "\\" in command:
        return CommandLocation.RELATIVE
    return CommandLocation.BARE


def launcher_name(command: str) -> str | None:
    """Name well-known launchers only; any other executable is withheld."""
    name = ntpath.basename(command.replace("/", "\\")).lower()
    for suffix in WINDOWS_EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    if re.fullmatch(r"python[0-9]+(?:\.[0-9]+)*", name):
        name = "python3" if name.startswith("python3") else "python"
    return name if name in KNOWN_LAUNCHERS else None


def package_pinned(launcher: str | None, args: list) -> bool | None:
    if launcher not in PACKAGE_LAUNCHERS:
        return None
    expect_value = False
    for value in args:
        if expect_value:
            return re.fullmatch(PINNED_PACKAGE, value) is not None
        option, separator, inline = value.partition("=")
        if option in PACKAGE_OPTIONS:
            if separator:
                return re.fullmatch(PINNED_PACKAGE, inline) is not None
            expect_value = True
            continue
        if value.startswith("-") or (launcher == "pipx" and value in PACKAGE_SUBCOMMANDS):
            continue
        return re.fullmatch(PINNED_PACKAGE, value) is not None
    return None


def endpoint_shape(endpoint: str, source: EndpointSource) -> EndpointShape:
    url = urlsplit(endpoint)
    host = url.hostname or ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        kind = (
            HostKind.LOOPBACK
            if host.lower() in LOCAL_HOSTS
            else HostKind.DNS_NAME
            if host
            else HostKind.INVALID
        )
    else:
        kind = (
            HostKind.LOOPBACK
            if address.is_loopback
            else HostKind.PRIVATE_ADDRESS
            if address.is_private or address.is_link_local
            else HostKind.PUBLIC_ADDRESS
        )
    return EndpointShape(
        source,
        url.scheme.lower(),
        kind,
        port_declared=url.port is not None,
        path_present=url.path not in ("", "/"),
        query_present=bool(url.query),
        userinfo_present=bool(url.username or url.password),
    )


def _transport(entry: dict) -> tuple[Transport, TransportEvidence]:
    declared = entry.get("type", entry.get("transport"))
    if isinstance(declared, str):
        key = declared.strip().lower()
        return DECLARED_TRANSPORTS.get(key, Transport.UNKNOWN), TransportEvidence.DECLARED
    if isinstance(entry.get("command"), str):
        return Transport.STDIO, TransportEvidence.INFERRED
    if any(isinstance(entry.get(key), str) for key in URL_FIELDS):
        return Transport.HTTP, TransportEvidence.INFERRED
    return Transport.UNKNOWN, TransportEvidence.NOT_ASSESSED


def auth_evidence(entry: dict, rules: set) -> list[AuthEvidence]:
    kinds: set[AuthEvidence] = set()
    if Rule.INLINE_CREDENTIAL in rules:
        kinds.add(AuthEvidence.INLINE_LITERAL)
    for fields, kind in ((ENV_FIELDS, AuthEvidence.ENV_REFERENCE), (HEADER_FIELDS, AuthEvidence.HEADER_REFERENCE)):
        for name in fields:
            values = entry.get(name, {})
            if any(secret_field(key) and _reference(value) for key, value in values.items()):
                kinds.add(kind)
    variable = entry.get(ENV_REFERENCE_FIELDS[0])
    if isinstance(variable, str) and variable.strip():
        kinds.add(AuthEvidence.ENV_REFERENCE)
    forwarded = entry.get(ENV_REFERENCE_FIELDS[1], [])
    if isinstance(forwarded, list) and any(
        isinstance(name, str) and secret_field(name) for name in forwarded
    ):
        kinds.add(AuthEvidence.ENV_REFERENCE)
    if any(isinstance(entry.get(name), dict) and entry[name] for name in HEADER_REFERENCE_FIELDS):
        kinds.add(AuthEvidence.HEADER_REFERENCE)
    args = entry.get("args", [])
    for index, value in enumerate(args):
        key, separator, inline = value.partition("=")
        if value.startswith("--") and secret_field(key):
            following = args[index + 1] if index + 1 < len(args) else None
            if _reference(inline if separator else following):
                kinds.add(AuthEvidence.ENV_REFERENCE)
        name, separator, content = value.partition(":")
        if separator and secret_field(name) and _reference(content):
            kinds.add(AuthEvidence.HEADER_REFERENCE)
    if any(value in CREDENTIAL_COMMAND_ARGUMENTS for value in args) or any(
        name in entry for name in CREDENTIAL_COMMAND_FIELDS
    ):
        kinds.add(AuthEvidence.CREDENTIAL_COMMAND)
    return sorted(kinds or {AuthEvidence.NONE_DECLARED}, key=lambda kind: kind.value)


def _entry_permissions(framework: str, entry: dict) -> ToolPermissions:
    allow_fields = ALLOW_FIELDS.get(framework, ())
    deny_fields = DENY_FIELDS.get(framework, ())
    if not allow_fields and not deny_fields:
        # This client's MCP entry format has no tool permission field.
        return ToolPermissions()
    permissions = ToolPermissions(PermissionStatus.NOT_DECLARED)
    for fields, attribute in ((allow_fields, "allowed_tools"), (deny_fields, "denied_tools")):
        for name in fields:
            if name in entry:
                setattr(permissions, attribute, _tool_list(entry[name]))
                permissions.status = PermissionStatus.DECLARED
                permissions.source = PermissionSource.SERVER_ENTRY
    if permissions.allowed_tools is not None:
        permissions.allows_all_tools = WILDCARD_TOOL in permissions.allowed_tools
    return permissions


def claude_settings(documents: list) -> dict:
    """Permission rules and project-server switches from Claude Code user settings."""
    for label, _, _, document in documents:
        if label == CLAUDE_SETTINGS_SOURCE and isinstance(document, dict):
            return document
    return {}


def _claude_rule_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def _claude_permissions(settings: dict, name: str) -> ToolPermissions:
    rules = settings.get("permissions", {})
    if not isinstance(rules, dict):
        return ToolPermissions()
    permissions = ToolPermissions()
    target = _claude_rule_name(name)
    for kind, attribute in zip(CLAUDE_PERMISSION_LISTS, ("allowed_tools", "denied_tools", "ask_tools")):
        entries = rules.get(kind, [])
        if not isinstance(entries, list):
            continue
        tools = []
        for rule in entries:
            if not isinstance(rule, str) or not rule.startswith(CLAUDE_RULE_PREFIX):
                continue
            server, _, tool = rule[len(CLAUDE_RULE_PREFIX):].partition("__")
            if server == target:
                tools.append(safe_tool_name(tool or WILDCARD_TOOL))
        if tools:
            setattr(permissions, attribute, tools[:MAX_DECLARED_TOOLS])
            permissions.status = PermissionStatus.DECLARED
            permissions.source = PermissionSource.CLIENT_SETTINGS
    if permissions.allowed_tools is not None:
        permissions.allows_all_tools = WILDCARD_TOOL in permissions.allowed_tools
    # Without a matching rule, project/local/managed settings could still apply: unknown.
    return permissions


def _describe(record: McpServer, entry: dict, name: str, settings: dict) -> None:
    rules = server_rules(entry)
    record.transport, record.transport_evidence = _transport(entry)
    command = entry.get("command")
    args = entry.get("args", [])
    if isinstance(command, str):
        record.launcher = launcher_name(command)
        record.command_location = command_location(command)
        record.argument_count = len(args)
        record.package_version_pinned = package_pinned(record.launcher, args)
    record.endpoints = [
        endpoint_shape(entry[key], EndpointSource.URL) for key in URL_FIELDS if key in entry
    ] + [
        endpoint_shape(value, EndpointSource.ARGUMENT)
        for value in args
        if value.startswith(REMOTE_ARGUMENT_PREFIXES)
    ]
    record.auth_evidence = auth_evidence(entry, rules)
    if record.framework == CLAUDE_TOOL:
        record.tool_permissions = _claude_permissions(settings, name)
    else:
        record.tool_permissions = _entry_permissions(record.framework, entry)
    if entry.get("disabled") is True or entry.get("enabled") is False:
        record.disabled, record.disabled_source = True, DisabledSource.ENTRY
    elif record.framework == CLAUDE_TOOL and record.scope == PROJECT_SCOPE:
        disabled = settings.get(CLAUDE_DISABLED_PROJECT_SERVERS, [])
        if isinstance(disabled, list) and name in disabled:
            record.disabled, record.disabled_source = True, DisabledSource.CLIENT_SETTINGS
    record.conduct_managed = dynamic_entry(entry)


def _apply_precedence(records: list[McpServer], framework: str) -> None:
    """Mark references a documented higher-precedence scope redefines (not verified)."""
    order = DOCUMENTED_PRECEDENCE.get(framework, ())
    rank = {scope: position for position, scope in enumerate(order)}
    for record in records:
        winners = [
            other.scope
            for other in records
            if other.reference_group == record.reference_group
            and rank.get(other.scope, len(order)) < rank.get(record.scope, len(order))
        ]
        if winners:
            record.overridden_by_scope = min(winners, key=lambda scope: rank[scope])


def build_inventory(
    subject_id: str, framework: str, documents: list
) -> tuple[list[McpServer], list[tuple[str, str]]]:
    """Inventory parsed sources; return records and (source, scope) of malformed entries.

    ``documents`` holds ``(label, scope, key, document)`` for sources already read by
    the scanner. Invalid server maps are skipped here because the scanner reports them.
    """
    settings = claude_settings(documents) if framework == CLAUDE_TOOL else {}
    records: list[McpServer] = []
    malformed: list[tuple[str, str]] = []
    for label, scope, key, document in documents:
        servers = document.get(key, {})
        if not isinstance(servers, dict):
            continue
        for index, (name, entry) in enumerate(servers.items(), start=1):
            if index > MAX_SERVERS_PER_SOURCE:
                break
            name = str(name)
            record = McpServer(
                digest(SERVER_ID_PREFIX, framework, scope, label, name),
                digest(REFERENCE_GROUP_PREFIX, framework, name),
                subject_id,
                framework,
                label,
                scope,
                index,
            )
            records.append(record)
            if not isinstance(entry, dict):
                record.evidence_status = EvidenceStatus.INVALID_ENTRY
                continue
            try:
                _describe(record, entry, name, settings)
            except ENTRY_ERRORS:
                records[-1] = McpServer(
                    record.id, record.reference_group, subject_id, framework, label, scope,
                    index, evidence_status=EvidenceStatus.INVALID_ENTRY,
                )
                try:
                    server_rules(entry)
                except ENTRY_ERRORS:
                    continue  # Already reported by the rule pass.
                malformed.append((label, scope))
    _apply_precedence(records, framework)
    return records, malformed
