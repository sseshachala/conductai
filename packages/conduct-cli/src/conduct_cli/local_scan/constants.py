"""Versioned local-scan vocabulary, bounds and user-safe rule descriptions."""

from enum import Enum

SCHEMA_VERSION = 1
RULESET_VERSION = "2026-12-11.1"
MAX_SERVERS_PER_SOURCE = 100
EXIT_SUCCESS = 0
EXIT_INCOMPLETE = 2
EXIT_FINDINGS = 1


class ScanStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# Ordering for `conduct scan --fail-on`; higher is more severe.
SEVERITY_RANK = {Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3}


class IssueCode(str, Enum):
    CONFIG_UNREADABLE = "config_unreadable"
    PATH_OUTSIDE_SCOPE = "path_outside_scope"
    PROJECT_UNAVAILABLE = "project_unavailable"
    INVALID_SERVER_MAP = "invalid_server_map"
    INVALID_SERVER_ENTRY = "invalid_server_entry"
    SERVER_LIMIT_EXCEEDED = "server_limit_exceeded"
    SCAN_FAILED = "scan_failed"
    UNSUPPORTED_PLATFORM = "unsupported_platform"


class Rule(str, Enum):
    INLINE_CREDENTIAL = "MCP-001"
    INSECURE_TRANSPORT = "MCP-002"
    # MCP configuration checks (#2693); details live in mcp_config_constants.
    REMOTE_WITHOUT_DECLARED_AUTH = "MCP-003"
    UNPINNED_PACKAGE = "MCP-004"
    INLINE_CODE_LAUNCHER = "MCP-005"
    TLS_VERIFICATION_DISABLED = "MCP-006"
    UNRESTRICTED_CODEX = "AGENT-001"
    BYPASSED_APPROVAL = "AGENT-002"
    # Declared tool authority (#2694); details live in permission_constants.
    ALL_TOOLS_PRE_APPROVED = "PERM-001"
    CROSS_SERVER_WILDCARD = "PERM-002"
    EXCESSIVE_AUTHORITY = "PERM-003"
    HIGH_RISK_TOOLS_UNAPPROVED = "PERM-004"


RULE_DETAILS = {
    Rule.INLINE_CREDENTIAL: (
        Severity.HIGH,
        "Credential stored directly in MCP configuration",
        (
            "Move the credential to a supported environment reference or credential store. "
            "Rotate it if the configuration has been shared or committed."
        ),
    ),
    Rule.INSECURE_TRANSPORT: (
        Severity.HIGH,
        "Remote MCP endpoint uses unencrypted HTTP",
        (
            "Use an HTTPS endpoint with verified authentication. "
            "This scan does not contact the endpoint or verify its authentication."
        ),
    ),
    Rule.UNRESTRICTED_CODEX: (
        Severity.HIGH,
        "Codex is configured without sandboxing or human approval",
        (
            "Use a restricted sandbox and an approval policy appropriate to the project. "
            "Review effective runtime settings before running an agent."
        ),
    ),
    Rule.BYPASSED_APPROVAL: (
        Severity.MEDIUM,
        "Claude Code default mode bypasses permission prompts",
        (
            "Remove the bypassPermissions default and review the tool permission allowlist. "
            "Runtime overrides are outside this scan's scope."
        ),
    ),
}

SECRET_FIELD_PARTS = frozenset({"token", "secret", "password", "passwd", "credential"})
SECRET_REFERENCE_FIELDS = frozenset({"bearer_token_env_var", "env_http_headers"})
SECRET_FIELD_NAMES = frozenset(
    {"authorization", "apikey", "privatekey", "accesskey", "clientsecret"}
)
PLACEHOLDER_PATTERN = r"(?:\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_][A-Za-z0-9_]*%)"
HTTP_SCHEME = "http"
REMOTE_SCHEMES = frozenset({"http", "https"})
LOCAL_HOSTS = frozenset({"localhost", "localhost."})
PROTECTION_UNVERIFIED = "unverified"
UNRESTRICTED_SANDBOX = "danger-full-access"
NO_APPROVAL_POLICY = "never"
BYPASS_PERMISSION_MODE = "bypassPermissions"
SOURCE_SIBLING_LABEL = ".json beside configured tool root"
# Text-report display only (JSON labels unchanged).
LEGACY_SCOPE_LABEL = "user (legacy location)"
PROJECT_DISPLAY_PREFIX = "<project>"
NOT_ASSESSED = "not_assessed"


class ConfigurationStatus(str, Enum):
    DETECTED = "detected"
    ROOT_ONLY = "root_only"
    INCOMPLETE = "incomplete"


class SourceStatus(str, Enum):
    MISSING = "missing"
    PARSED = "parsed"
    PARTIAL = "partial"
    INVALID = "invalid"
    UNREADABLE = "unreadable"
    OUTSIDE_SCOPE = "outside_scope"


class InstallationStatus(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    NOT_ASSESSED = "not_assessed"


class HomeLocation(str, Enum):
    DEFAULT = "default"
    ENVIRONMENT = "environment"


# Catalog surface -> (executables looked up on PATH, macOS application bundles).
# Existence only: never executed, opened or reported by path. A shared configuration
# root cannot tell Codex CLI from Desktop, so each surface carries its own probe.
SURFACE_PROBES = {
    "claude-code": (("claude",), ()),
    "codex-cli": (("codex",), ()),
    "codex-desktop": ((), ("Codex.app",)),
    "cursor": (("cursor",), ("Cursor.app",)),
    "windsurf": (("windsurf",), ("Windsurf.app",)),
    "copilot-cli": (("copilot",), ()),
}
MACOS_PLATFORM = "darwin"
MACOS_SYSTEM_APPLICATIONS = "/Applications"
MACOS_USER_APPLICATIONS = "Applications"

# Vendor-documented MCP scope precedence, highest first. Reported as documentation,
# not as the client's effective merged configuration (trust and flags are unverified).
DOCUMENTED_PRECEDENCE = {
    "claude-code": ("project", "user", "legacy-user"),
    "codex": ("project", "user"),
    "cursor": ("project", "user"),
    "windsurf": ("user",),
    "copilot-cli": ("user",),
}


LIMITATIONS = (
    "Only supported configuration files are inspected; running processes and sessions are not inspected.",
    "MCP commands are never executed; endpoints, tool capabilities and authentication are not verified.",
    "No findings does not mean secure. Runtime overrides, effective permissions and enforcement are unverified.",
    "Only explicitly selected project files are inspected; nested project entries are not traversed.",
    "Reports remain local and anonymous. No account, device fingerprint, telemetry or upload is created.",
    "Installation evidence is executable/application presence only; client versions and running sessions are not assessed.",
    "Shared Codex configuration cannot be attributed to the CLI or Desktop app; each is reported as a separate surface.",
    "Sources are assessed independently; documented precedence is listed, but project trust and effective merged settings are not verified.",
)

LOGIN_COMMAND = "conduct login --no-sync"
WORKSPACE_COMMAND = "conduct switch"
POLICY_PREVIEW_COMMAND = "conduct guard sync --dry-run"
TOOL_SETUP_COMMAND = "conduct guard tool setup --tool {tool}"
TOOL_VERIFY_COMMAND = "conduct guard tool verify --tool {tool}"

EVENT_STARTED = "local_scan_started"
EVENT_COMPLETED = "local_scan_completed"
EVENT_FAILED = "local_scan_failed"
