"""Vocabulary, name heuristics and rule text for declared tool-authority analysis.

Everything here describes what configuration declares. The tools a server actually
offers are never listed, so category labels derived from configured tool names are a
heuristic and are always reported with ``Confidence.NAME_HEURISTIC``.
"""

from enum import Enum

from .constants import Rule, Severity


class Grant(str, Enum):
    """What an allow entry means for the client that declared it."""

    PRE_APPROVED = "pre_approved"  # Claude Code settings allow: runs without a prompt.
    EXPOSED = "exposed"  # Server-entry allowlist: visible to the agent; approval is separate.
    NOT_ASSESSED = "not_assessed"


class ToolScope(str, Enum):
    ALL_TOOLS = "all_tools"
    LISTED_TOOLS = "listed_tools"
    NO_ALLOWLIST = "no_allowlist"  # Every offered tool except denied ones stays available.
    NOT_ASSESSED = "not_assessed"


class Assessment(str, Enum):
    ASSESSED = "assessed"
    UNKNOWN = "unknown"
    NOT_EFFECTIVE = "not_effective"  # Disabled, or redefined by a documented higher scope.


class ApprovalMode(str, Enum):
    AUTO_APPROVE = "auto_approve"
    PROMPTS = "prompts"
    NOT_DECLARED = "not_declared"
    NOT_ASSESSED = "not_assessed"


class Confidence(str, Enum):
    DECLARED = "declared"  # Read directly from a configuration field.
    NAME_HEURISTIC = "name_heuristic"  # Inferred from a configured tool name only.


class RiskCategory(str, Enum):
    COMMAND_EXECUTION = "command_execution"
    FILESYSTEM_WRITE = "filesystem_write"
    NETWORK_ACCESS = "network_access"


class AuthorityLevel(str, Enum):
    EXCESSIVE = "excessive"
    BROAD = "broad"
    NOT_RESTRICTED = "not_restricted"
    UNKNOWN = "unknown"
    SCOPED = "scoped"
    NO_EFFECTIVE_SERVERS = "no_effective_servers"


class Control(str, Enum):
    """Benign controls observed in configuration; none of them is verified enforcement."""

    LISTED_ALLOWLIST = "listed_allowlist"
    DENY_RULES = "deny_rules"
    ASK_RULES = "ask_rules"
    DISABLED = "disabled"
    DOCUMENTED_OVERRIDE = "documented_override"


class Recommendation(str, Enum):
    LIST_TOOLS_INSTEAD_OF_WILDCARD = "list_tools_instead_of_wildcard"
    REMOVE_CROSS_SERVER_WILDCARD = "remove_cross_server_wildcard"
    RESTORE_APPROVAL_OR_RESTRICT_TOOLS = "restore_approval_or_restrict_tools"
    REQUIRE_APPROVAL_FOR_HIGH_RISK_TOOLS = "require_approval_for_high_risk_tools"
    DECLARE_TOOL_RESTRICTION = "declare_tool_restriction"
    REVIEW_UNREAD_PERMISSION_SCOPES = "review_unread_permission_scopes"


class Unknown(str, Enum):
    TOOLS_OFFERED = "tools_offered_not_assessed"
    PERMISSIONS = "permissions_not_assessed"
    INVALID_ENTRY = "invalid_entry"
    APPROVAL_MODE = "approval_mode_not_assessed"
    OTHER_SETTINGS_SCOPES = "other_settings_scopes_not_read"


BASIS = "declared_configuration_only"

# Client approval settings read from already-parsed documents (no other scopes).
CLAUDE_MODE_FIELD = "defaultMode"
CLAUDE_AUTO_APPROVE_MODES = frozenset({"bypassPermissions"})
CLAUDE_PROMPT_MODES = frozenset({"default", "acceptEdits", "plan", "dontAsk"})
CODEX_APPROVAL_FIELD = "approval_policy"
CODEX_AUTO_APPROVE_POLICIES = frozenset({"never"})
CODEX_PROMPT_POLICIES = frozenset({"untrusted", "on-request", "on-failure"})
# Clients whose server-entry "no list" means every offered tool stays available.
NO_LIST_EXPOSES_ALL = frozenset({"codex", "copilot-cli", "windsurf"})

# Conservative name tokens. A name is split on separators and camelCase, lower-cased.
COMMAND_TOKENS = frozenset(
    {"shell", "bash", "sh", "zsh", "powershell", "pwsh", "cmd", "terminal", "subprocess", "spawn"}
)
COMMAND_VERBS = frozenset({"exec", "execute", "run", "eval"})
COMMAND_OBJECTS = frozenset({"command", "commands", "cmd", "script", "scripts", "code", "process", "program", "python", "js", "javascript"})
STANDALONE_COMMAND_NAMES = frozenset({("exec",), ("execute",)})
WRITE_VERBS = frozenset(
    {"write", "edit", "delete", "remove", "rm", "move", "rename", "create", "append", "overwrite", "patch", "save"}
)
FILE_OBJECTS = frozenset(
    {"file", "files", "dir", "dirs", "directory", "directories", "folder", "folders", "path", "paths", "fs", "filesystem"}
)
WRITE_TOKENS = frozenset({"mkdir", "rmdir", "unlink", "chmod", "chown"})
NETWORK_TOKENS = frozenset({"curl", "wget", "http", "https", "url", "urls", "webhook", "download", "upload", "navigate"})
FETCH_OBJECTS = frozenset({"web", "url", "page", "webpage", "site", "uri", "http", "https"})
FETCH_VERB = "fetch"

PERMISSION_RULE_DETAILS = {
    Rule.ALL_TOOLS_PRE_APPROVED: (
        Severity.MEDIUM,
        "Every tool of an MCP server is pre-approved without deny or ask rules",
        (
            "Replace the server-wide allow rule with the specific tools the work needs, "
            "or add ask/deny rules for tools that change data or run commands."
        ),
    ),
    Rule.CROSS_SERVER_WILDCARD: (
        Severity.MEDIUM,
        "A Claude Code allow rule uses a wildcard across MCP servers",
        (
            "Allow named servers or tools instead of a cross-server wildcard. "
            "Whether the client honors the wildcard is not verified by this scan."
        ),
    ),
    Rule.EXCESSIVE_AUTHORITY: (
        Severity.HIGH,
        "Agent auto-approval is combined with unrestricted MCP tool access",
        (
            "Restore approval prompts, or restrict each MCP server to listed tools. "
            "Runtime flags and effective merged settings are not verified."
        ),
    ),
    Rule.HIGH_RISK_TOOLS_UNAPPROVED: (
        Severity.MEDIUM,
        "Tools named like command, file-write or network actions run without approval (name heuristic)",
        (
            "Move these tools to ask rules or remove them from the allowlist. "
            "Categories are inferred from configured tool names and may be incomplete or wrong."
        ),
    ),
}
