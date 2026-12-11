"""Passive MCP configuration checks built on the per-server inventory.

MCP-003 to MCP-006 cover declared authentication, package pinning, inline-code launchers
and disabled TLS verification. Each finding links to its inventory record and carries
evidence from fixed vocabularies only: never names, commands, arguments, hosts, paths,
environment names or values. Servers are never started and endpoints never contacted.
"""

from __future__ import annotations

import ntpath
import re

from .constants import Rule
from .inventory_constants import (
    AuthEvidence,
    EndpointSource,
    EvidenceStatus,
    HostKind,
)
from .mcp_config_constants import (
    CONFIG_RULE_DETAILS,
    EXECUTABLE_SUFFIXES,
    INTERPRETER_EVAL_OPTIONS,
    INTERPRETER_EVAL_SUBCOMMANDS,
    POSIX_SHELLS,
    POWERSHELL_COMMAND,
    POWERSHELL_ENCODED,
    POWERSHELL_ENCODED_PREFIX,
    POWERSHELLS,
    PYTHON_EXECUTABLE,
    SHELL_CONTROL_MARKERS,
    TLS_DISABLE_ARGUMENTS,
    TLS_DISABLE_ENV,
    WINDOWS_COMMAND_OPTIONS,
    WINDOWS_COMMAND_SHELL,
    InlineCode,
    TlsLocation,
)
from .models import Finding, McpServer
from .rules import literal_value

EXCLUDED_HOSTS = (HostKind.LOOPBACK, HostKind.INVALID)


def executable_name(command: str) -> str:
    """Lower-case executable name without directory or Windows suffix."""
    name = ntpath.basename(command.replace("/", "\\")).lower()
    for suffix in EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return "python" if re.fullmatch(PYTHON_EXECUTABLE, name) else name


def _command_line(entry: dict) -> tuple[str, list[str]]:
    """Executable name and string arguments, splitting a shell-style command string."""
    command = entry.get("command")
    args = [value for value in entry.get("args", []) if isinstance(value, str)]
    if not isinstance(command, str) or not command.strip():
        return "", args
    name = executable_name(command)
    words = command.split()
    # "bash -c ..." in one string; "C:\Program Files\x.exe" keeps its full path.
    if len(words) > 1 and name not in POSIX_SHELLS | POWERSHELLS:
        first = executable_name(words[0])
        if first in POSIX_SHELLS | POWERSHELLS | {WINDOWS_COMMAND_SHELL} or (
            first in INTERPRETER_EVAL_OPTIONS or first in INTERPRETER_EVAL_SUBCOMMANDS
        ):
            return first, words[1:] + args
    return name, args


def _powershell_inline(option: str) -> InlineCode | None:
    if not option.startswith(("-", "/")) or len(option) < 2:
        return None
    flag = option[1:].lower()
    if flag in POWERSHELL_ENCODED or flag.startswith(POWERSHELL_ENCODED_PREFIX):
        return InlineCode.ENCODED_COMMAND
    if POWERSHELL_COMMAND.startswith(flag):
        return InlineCode.SHELL_COMMAND
    return None


def _shell_text(rest: list[str]) -> bool:
    """Command text that chains, pipes, redirects or substitutes, not a plain wrapper."""
    text = " ".join(rest)
    return any(marker in text for marker in SHELL_CONTROL_MARKERS)


def inline_code(entry: dict) -> InlineCode | None:
    """Inline program text passed to a shell or interpreter before any script operand.

    Plain wrappers such as ``cmd /c npx pkg`` or ``bash -c "npx pkg"`` are common on
    Windows and with version managers; shells are flagged only for control syntax.
    """
    name, args = _command_line(entry)
    for position, value in enumerate(args):
        rest = args[position + 1:]
        option = value.split("=", 1)[0]
        if name in POSIX_SHELLS:
            if value.startswith("-") and not value.startswith("--") and "c" in value[1:]:
                return InlineCode.SHELL_COMMAND if _shell_text(rest) else None
        elif name == WINDOWS_COMMAND_SHELL:
            if value.lower() in WINDOWS_COMMAND_OPTIONS:
                return InlineCode.SHELL_COMMAND if _shell_text(rest) else None
            continue  # cmd switches precede the command text in any order.
        elif name in POWERSHELLS:
            kind = _powershell_inline(value)
            if kind is not None or value.lower().startswith(("-f", "/f")):
                return kind  # -File names a script operand.
            continue
        elif option in INTERPRETER_EVAL_OPTIONS.get(name, ()):
            return InlineCode.INTERPRETER_EVAL
        elif value in INTERPRETER_EVAL_SUBCOMMANDS.get(name, ()):
            return InlineCode.INTERPRETER_EVAL
        if not value.startswith("-"):
            return None  # First script/module operand: later options belong to it.
    return None


def tls_disabled(entry: dict) -> TlsLocation | None:
    env = entry.get("env", {})
    if isinstance(env, dict):
        for key, value in env.items():
            disabling = TLS_DISABLE_ENV.get(str(key).upper())
            # Environment references are resolved at launch and are not assessed.
            if disabling and literal_value(str(value)) and str(value).strip() in disabling:
                return TlsLocation.ENVIRONMENT
    args = entry.get("args", [])
    if any(
        isinstance(value, str) and value.split("=", 1)[0].lower() in TLS_DISABLE_ARGUMENTS
        for value in args
    ):
        return TlsLocation.ARGUMENT
    return None


def _unauthenticated_remote(record: McpServer) -> dict | None:
    if record.auth_evidence != [AuthEvidence.NONE_DECLARED]:
        return None
    for endpoint in record.endpoints:
        if (
            endpoint.source == EndpointSource.URL
            and endpoint.host_kind not in EXCLUDED_HOSTS
        ):
            return {
                "transport": record.transport.value,
                "scheme": endpoint.scheme,
                "host_kind": endpoint.host_kind.value,
                "auth_evidence": AuthEvidence.NONE_DECLARED.value,
            }
    return None


def server_checks(record: McpServer, entry: dict) -> dict:
    """Rule -> evidence for one observed, enabled, non-Conduct inventory record."""
    checks: dict = {}
    remote = _unauthenticated_remote(record)
    if remote is not None:
        checks[Rule.REMOTE_WITHOUT_DECLARED_AUTH] = remote
    if record.package_version_pinned is False:
        checks[Rule.UNPINNED_PACKAGE] = {
            "launcher": record.launcher,
            "package_version_pinned": False,
        }
    kind = inline_code(entry)
    if kind is not None:
        checks[Rule.INLINE_CODE_LAUNCHER] = {"inline_code": kind.value}
    location = tls_disabled(entry)
    if location is not None:
        checks[Rule.TLS_VERIFICATION_DISABLED] = {
            "tls_verification": "disabled",
            "location": location.value,
        }
    return checks


def _entries(documents: list) -> dict:
    """(source, scope, one-based index) -> entry, matching the inventory bound."""
    entries: dict = {}
    for label, scope, key, document in documents:
        servers = document.get(key, {}) if isinstance(document, dict) else {}
        if isinstance(servers, dict):
            for index, entry in enumerate(servers.values(), start=1):
                entries.setdefault((label, scope, index), entry)
    return entries


def config_findings(records: list[McpServer], documents: list) -> list[Finding]:
    """Configuration findings for inventory records; disabled and managed entries skipped."""
    entries = _entries(documents)
    findings: list[Finding] = []
    for record in records:
        entry = entries.get((record.source, record.scope, record.server_index))
        if (
            record.evidence_status != EvidenceStatus.OBSERVED
            or record.disabled
            or record.conduct_managed
            or not isinstance(entry, dict)
        ):
            continue
        for rule, evidence in sorted(server_checks(record, entry).items()):
            severity, title, remediation, limitation = CONFIG_RULE_DETAILS[rule]
            findings.append(
                Finding(
                    rule,
                    severity,
                    title,
                    remediation,
                    record.subject_id,
                    record.source,
                    record.scope,
                    record.server_index,
                    mcp_server_id=record.id,
                    evidence=evidence,
                    limitation=limitation,
                )
            )
    return findings


def link_findings(findings: list[Finding], records: list[McpServer]) -> None:
    """Attach inventory IDs to entry-level findings (including MCP-001 and MCP-002)."""
    ids = {
        (record.subject_id, record.source, record.scope, record.server_index): record.id
        for record in records
    }
    for finding in findings:
        if finding.server_index is not None and finding.mcp_server_id is None:
            finding.mcp_server_id = ids.get(
                (finding.subject_id, finding.source, finding.scope, finding.server_index)
            )
