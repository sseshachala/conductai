"""Vocabulary and bounds for the passive per-server MCP inventory."""

from enum import Enum

# Stable identifiers are truncated SHA-256 digests; labels and values never appear.
SERVER_ID_PREFIX = "mcp-"
REFERENCE_GROUP_PREFIX = "mcpref-"
DIGEST_LENGTH = 16
MAX_DECLARED_TOOLS = 100
SAFE_TOOL_NAME = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}|\*"
REDACTED = "redacted"
# Values that look like credentials are withheld even when they fit the safe pattern.
CREDENTIAL_SHAPES = (
    r"(?i)^(?:cond_|sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|glpat-|eyJ)",
    # Long unbroken mixed alphanumerics; snake_case tool names stay readable.
    r"(?=[A-Za-z0-9+/=-]*[0-9])(?=[A-Za-z0-9+/=-]*[A-Za-z])[A-Za-z0-9+/=-]{32,}",
)
WILDCARD_TOOL = "*"


class Transport(str, Enum):
    STDIO = "stdio"
    HTTP = "http"
    SSE = "sse"
    UNKNOWN = "unknown"


# Declared `type` values; streamable HTTP is reported as http.
DECLARED_TRANSPORTS = {
    "stdio": Transport.STDIO,
    "local": Transport.STDIO,
    "sse": Transport.SSE,
    "http": Transport.HTTP,
    "streamable-http": Transport.HTTP,
    "streamablehttp": Transport.HTTP,
    "streamable_http": Transport.HTTP,
}


class TransportEvidence(str, Enum):
    DECLARED = "declared"
    INFERRED = "inferred"
    NOT_ASSESSED = "not_assessed"


class EvidenceStatus(str, Enum):
    OBSERVED = "observed_from_config"
    INVALID_ENTRY = "invalid_entry"


class AuthEvidence(str, Enum):
    ENV_REFERENCE = "env_reference"
    HEADER_REFERENCE = "header_reference"
    CREDENTIAL_COMMAND = "credential_command"
    INLINE_LITERAL = "inline_literal"
    NONE_DECLARED = "none_declared"
    NOT_ASSESSED = "not_assessed"


class CommandLocation(str, Enum):
    BARE = "bare"
    ABSOLUTE = "absolute"
    RELATIVE = "relative"
    HOME = "home"


class HostKind(str, Enum):
    LOOPBACK = "loopback"
    PRIVATE_ADDRESS = "private_address"
    PUBLIC_ADDRESS = "public_address"
    DNS_NAME = "dns_name"
    INVALID = "invalid"


class EndpointSource(str, Enum):
    URL = "url"
    ARGUMENT = "argument"


class PermissionStatus(str, Enum):
    DECLARED = "declared"
    NOT_DECLARED = "not_declared"
    NOT_ASSESSED = "not_assessed"


class PermissionSource(str, Enum):
    SERVER_ENTRY = "server_entry"
    CLIENT_SETTINGS = "client_settings"


class DisabledSource(str, Enum):
    ENTRY = "entry"
    CLIENT_SETTINGS = "client_settings"


# Well-known launchers are reported by name; any other executable is withheld.
KNOWN_LAUNCHERS = frozenset(
    {
        "npx", "npm", "pnpm", "yarn", "bunx", "bun", "deno", "node",
        "uvx", "uv", "pipx", "python", "python3", "py",
        "docker", "podman", "java", "go", "dotnet", "cargo",
    }
)
# Launchers whose first positional argument names a package or image.
PACKAGE_LAUNCHERS = frozenset({"npx", "bunx", "uvx", "pipx"})
WINDOWS_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".ps1")
PINNED_PACKAGE = r"@?[^@=\s]+(?:@|==)v?[0-9][A-Za-z0-9.+-]*"
# pipx takes `run` before the package; other launchers take it first.
PACKAGE_SUBCOMMANDS = frozenset({"run"})
# Options whose value names the package instead of the first positional argument.
PACKAGE_OPTIONS = frozenset({"-p", "--package", "--from"})
REMOTE_ARGUMENT_PREFIXES = ("http://", "https://")
CREDENTIAL_COMMAND_ARGUMENTS = frozenset({"--header-command"})
CREDENTIAL_COMMAND_FIELDS = frozenset({"headersHelper"})
ENV_FIELDS = ("env",)
HEADER_FIELDS = ("headers", "http_headers", "httpHeaders")
# Codex: bearer token / headers resolved from named environment variables.
ENV_REFERENCE_FIELDS = ("bearer_token_env_var", "env_vars")
HEADER_REFERENCE_FIELDS = ("env_http_headers",)
URL_FIELDS = ("url", "serverUrl")
HOME_PREFIXES = (r"^~(?:[/\\]|$)", r"^/(?:Users|home)/[^/]+", r"^[A-Za-z]:[\\/]Users[\\/]")

# Client-specific declared tool permission fields inside an MCP entry.
ALLOW_FIELDS = {"codex": ("enabled_tools",), "copilot-cli": ("tools",)}
DENY_FIELDS = {"codex": ("disabled_tools",), "windsurf": ("disabledTools",)}
# Claude Code holds MCP permissions in settings.json, not inside server entries.
CLAUDE_TOOL = "claude-code"
CLAUDE_SETTINGS_SOURCE = "settings.json"
CLAUDE_RULE_PREFIX = "mcp__"
CLAUDE_PERMISSION_LISTS = ("allow", "deny", "ask")
CLAUDE_ENABLED_PROJECT_SERVERS = "enabledMcpjsonServers"
CLAUDE_DISABLED_PROJECT_SERVERS = "disabledMcpjsonServers"
CLAUDE_ENABLE_ALL_PROJECT_SERVERS = "enableAllProjectMcpServers"
PROJECT_SCOPE = "project"
