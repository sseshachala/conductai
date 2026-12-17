"""Server-side redaction at every point where Guard persists or returns audit text (#2688).

Clients (CLI hooks, gateway callers, MCP agents) are expected to redact before
upload, but the server never relies on that: text and structured payloads are
scrubbed again before they reach ``guard_audit_events``, notifications or logs.

Safe provenance (rule id, decision, hashes, request/actor correlation, byte
counts) is never touched. Findings are labels only, never matched values.
Redaction fails closed: if a value cannot be scrubbed it is replaced, not stored.
"""
from __future__ import annotations

from typing import Any

import structlog

from app.contracts.constants import REDACTED_PLACEHOLDER
from app.contracts.redaction import redact_payload
from app.core.pii import redact_secrets

log = structlog.get_logger(__name__)

UNAVAILABLE_PLACEHOLDER = "[REDACTED:unavailable]"


def scrub_text(value: str | None) -> str | None:
    """Return ``value`` with credentials replaced by ``[REDACTED:<label>]`` markers."""
    if not value or not isinstance(value, str):
        return value
    try:
        return redact_secrets(value)[0]
    except Exception:  # noqa: BLE001 - fail closed: never persist what we could not scrub
        log.warning("guard.audit.redaction_failed", kind="text")
        return UNAVAILABLE_PLACEHOLDER


def scrub_json(value: Any) -> Any:
    """Scrub a JSON-compatible structure (dict, list or scalar), including secret-named keys."""
    if value is None:
        return None
    try:
        if isinstance(value, dict):
            return redact_payload(value)[0]
        if isinstance(value, (list, tuple)):
            return redact_payload({"items": list(value)})[0]["items"]
        if isinstance(value, str):
            return scrub_text(value)
        return value
    except Exception:  # noqa: BLE001 - fail closed
        log.warning("guard.audit.redaction_failed", kind="json")
        return {"__redacted__": REDACTED_PLACEHOLDER}
