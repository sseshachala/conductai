"""Constants for `conduct guard tool verify` (#2696). Keep in step with the API's
``app/modules/guard/verification.py`` (reserved canary session shape) and the
conduct-base ``conduct-verify-canary`` rule."""
from __future__ import annotations

SCHEMA_VERSION = 1

# Reserved canary session: a valid UUID with this fixed first group. The API
# keeps canary events in the audit chain without notifications and without
# counting them as observed installation traffic.
VERIFY_SESSION_PREFIX = "c0de5afe-"

# conduct-base (>= 2.19.0) blocks this marker followed by 32 random hex digits.
CANARY_RULE_ID = "conduct-verify-canary"
CANARY_MARKER = "conduct-guard-verify-canary-"
MIN_BASE_PACK = "2.19.0"

# Canary reads name a relative path in a directory that is never created:
# nothing is read, written or executed, and no model or provider is called.
CANARY_DIR = "conduct-guard-verify"
ALLOW_TEMPLATE = CANARY_DIR + "/allow-{nonce}.txt"
BLOCK_TEMPLATE = CANARY_DIR + "/" + CANARY_MARKER + "{nonce}"

# Clients whose installed pre-tool hook can run a canary: (config file, hook event).
CANARY_HOOKS = {
    "claude-code": ("settings.json", "PreToolUse"),
    "codex": ("hooks.json", "PreToolUse"),
    "copilot-cli": ("hooks/conduct-guard.json", "preToolUse"),
    "cursor": ("hooks.json", "preToolUse"),
    "windsurf": ("hooks.json", "pre_read_code"),
}

# Environment the client itself sets, so the hook attributes the event to it.
# Variables that would make the hook detect a different client are removed.
SURFACE_ENV = {
    "claude-code": {"CLAUDECODE": "1"},
    "codex": {"CODEX_CLI_VERSION": "conduct-verify"},
}
CONFLICTING_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_CLI_VERSION",
                   "CODEX_SESSION_ID", "CONDUCT_HOOK_SURFACE")

HOOK_TIMEOUT_SECONDS = 30
API_TIMEOUT_SECONDS = 8
DEFAULT_WAIT_SECONDS = 20
MAX_WAIT_SECONDS = 60
POLL_INTERVAL_SECONDS = 2
OBSERVED_FRESH_DAYS = 7

EVIDENCE_PATH = "/guard/events/verification"
RECORD_DIR = "verification"  # under ~/.conduct

# State vocabularies (stable; part of the JSON contract).
CONFIGURED_STATES = ("configured", "partial", "not_configured", "not_installed", "unreadable")
OBSERVED_STATES = ("observed", "stale", "not_observed", "denied", "offline", "unsupported", "error")
VERIFIED_STATES = ("verified", "unconfirmed", "failed", "not_run", "unsupported")

PROOF_VERIFIED = (
    "At {at}, the Conduct-managed pre-tool hook for {tool} on this installation allowed a "
    "harmless read ({allow_event}) and blocked a canary read under rule {rule} ({block_event}). "
    "The API recorded both for this installation under policy hash {policy_hash}; the local "
    "signed policy version was {policy_version}. This shows the hook runs and enforces the "
    "synced policy on this installation at that time. It does not show that every tool call, "
    "MCP call or model request is governed."
)
PROOF_CONFIGURED = (
    "Conduct-managed entries are present in this tool's configuration files. Configuration "
    "alone does not show that the tool runs them or that any policy is enforced."
)
PROOF_OBSERVED = (
    "The API recorded installation-linked hook activity (not a verification canary). It shows "
    "the hook ran at that time, not that it blocks anything."
)
