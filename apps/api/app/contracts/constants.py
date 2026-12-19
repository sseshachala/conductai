"""Constants for the shared security-event contract (E01-S04, #2681)."""
from __future__ import annotations

import re

# Envelope version = "MAJOR.MINOR". Rules: docs/architecture/shared-contracts.md
CURRENT_SCHEMA_VERSION = "1.0"
SUPPORTED_MAJOR_VERSIONS: frozenset[int] = frozenset({1})
SCHEMA_VERSION_RE = re.compile(r"^(\d{1,3})\.(\d{1,4})$")

# <domain>.<noun>[.<verb>] lower snake segments, e.g. guard.decision.recorded
EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}$")
EVENT_TYPE_MAX_LEN = 100

ACTOR_TYPES: frozenset[str] = frozenset({"user", "agent", "service", "system"})
# Mirrors GuardAuditEvent.source plus non-guard emitters.
SOURCE_SURFACES: frozenset[str] = frozenset(
    {"hook", "gateway", "mcp", "workflow", "cli", "api", "web", "worker", "webhook"}
)

REDACTION_STATE_REDACTED = "redacted"
REDACTION_STATE_NOT_REQUIRED = "not_required"
REDACTION_STATES: frozenset[str] = frozenset(
    {REDACTION_STATE_REDACTED, REDACTION_STATE_NOT_REQUIRED}
)
REDACTION_RULESET_VERSION = "pii-v1"
REDACTED_PLACEHOLDER = "[REDACTED]"

# Payload keys whose string values are always treated as secret-bearing.
SENSITIVE_KEY_RE = re.compile(
    r"(password|passwd|secret|api[_\-]?key|authorization|private[_\-]?key|"
    r"access[_\-]?token|refresh[_\-]?token|bearer|credential|client[_\-]?secret)",
    re.IGNORECASE,
)

MAX_PAYLOAD_DEPTH = 8
MAX_ID_LEN = 255

# Entity reference schemas and the catalogue share one MAJOR.MINOR line,
# versioned independently of the event envelope (additive-only within a major).
ENTITY_SCHEMA_VERSION = "1.0"
