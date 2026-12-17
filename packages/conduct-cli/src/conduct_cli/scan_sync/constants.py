"""Fixed contract for opt-in scan sync: disclosed fields, limits and local state names."""

from __future__ import annotations

import re

# Bump when the disclosed field list changes; older consent then no longer covers the upload.
FIELDS_VERSION = 1
STATE_VERSION = 1
STATE_FILENAME = "scan-sync.json"

SCAN_PATH = "/guard/discover/scan"
DEVICE_PATH = "/guard/discover/devices/{device_id}"

# Bounded retry: at most MAX_ATTEMPTS requests per sync, exponential backoff capped.
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 8.0
REQUEST_TIMEOUT_SECONDS = 20
RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})

# Matches the dashboard's freshness window (apps/api discovery_inventory.FRESH_FOR).
STALE_AFTER_HOURS = 24
# Server-side retention for synced inventory that stops reporting (days).
RETENTION_DAYS = 90

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

TRIGGER_CLI = "cli"
TRIGGER_WATCH = "watch"

# The exact metadata that leaves the machine. Anything not listed is dropped before upload.
SYNCED_FIELDS = (
    ("device_id", "Random identifier created for this machine (not a hardware or user ID)"),
    ("status / errors", "Whether the scan completed, plus fixed error codes such as config_unreadable"),
    ("installation_id", "SHA-256 of the tool name and its configuration directory; the path itself is not sent"),
    ("framework", "Supported tool name, for example claude-code, codex or cursor"),
    ("detection", "installed, running (executable name matched locally) or possible_integration"),
    ("signals", "Which kind of evidence was found: tool_installation, running_executable, dependency_manifest"),
    ("hooks/mcp/gateway configured", "true/false: whether the Conduct-managed hook, MCP entry or gateway URL is configured"),
    ("config_unreadable", "true when a configuration file could not be parsed"),
    ("mcp_servers", "Per MCP entry: hashed ID, label (redacted if it looks like a credential), scope, transport, disabled"),
    ("drift", "Counts of installations added, removed and changed since the last successful sync"),
)

NOT_SYNCED = (
    "No file contents, file paths, command lines, arguments, environment values, URLs or tokens.",
    "No findings text, prompts, source code or MCP tool results.",
    "The full conduct scan report (scan-report-v1) stays local.",
)

ENFORCEMENT_NOTE = (
    "Synced data shows configuration observed on this machine. "
    "Configuration is not proof that any tool call was governed or enforced."
)

ALLOWED_EVIDENCE_FLAGS = ("hooks_configured", "mcp_configured", "gateway_configured", "config_unreadable")
ALLOWED_SIGNALS = frozenset({"tool_installation", "running_executable", "dependency_manifest"})
ALLOWED_DETECTIONS = frozenset({"installed", "running", "possible_integration"})
ALLOWED_SCOPES = frozenset({"user", "legacy-user", "project"})
ALLOWED_TRANSPORTS = frozenset({"stdio", "http", "sse", "streamable-http", "unknown"})
ALLOWED_ERRORS = frozenset(
    {"config_unreadable", "manifest_unreadable", "process_unreadable", "process_scan_unavailable", "scan_failed"}
)
MAX_MCP_SERVERS = 100
HASH_PATTERN = re.compile(r"[a-f0-9]{64}")
LABEL_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
CREDENTIAL_PREFIX = re.compile(r"(?i)(cond_|sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)")
REDACTED = "redacted"
