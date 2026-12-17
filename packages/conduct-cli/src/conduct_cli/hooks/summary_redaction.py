"""Redact credentials from hook input summaries before they are journaled or uploaded (#2688).

The server redacts again on ingest (``apps/api/app/modules/guard/audit_redaction.py``); doing it
here as well keeps raw secrets out of the local journal and off the wire. Patterns mirror the
server detector (``app/core/pii.py``) for the structural and bare token formats and the
keyword-context catch-all. A value is replaced by ``[REDACTED:<label>]``; the label is the only
thing retained about it.
"""
from __future__ import annotations

import re

_CONTEXT_KEYWORDS = (
    r"api[_\-]?key|token|password|passwd|secret|auth(?:orization)?|credential|access[_\-]?key|"
    r"private[_\-]?key|client[_\-]?secret|bearer|api[_\-]?token|service[_\-]?key"
)

_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----[\s\S]*?"
                r"-----END (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"), "[REDACTED:private_key]"),
    (re.compile(r"\bAKIA[A-Z0-9]{16}\b"), "[REDACTED:aws_access_key]"),
    (re.compile(r"\bgh[psotr]_[A-Za-z0-9]{36,}\b"), "[REDACTED:github_token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b"), "[REDACTED:github_fine_grained_pat]"),
    (re.compile(r"\bxox[bpsr]-[0-9A-Za-z\-]{30,}\b"), "[REDACTED:slack_token]"),
    (re.compile(r"\b(?:sk|pk)-[A-Za-z0-9\-_]{20,}\b"), "[REDACTED:secret_key]"),
    (re.compile(r"\b(?:sk|pk|rk|whsec)_(?:live|test)_[A-Za-z0-9]{24,}\b"), "[REDACTED:stripe_key]"),
    (re.compile(r"\bcond_[a-z]+_[A-Za-z0-9_\-]{16,}\b"), "[REDACTED:conduct_token]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_\.]{32,}\b"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)([a-z][a-z0-9+\-.]*://[^:@/\s]+:)([^@/\s]{4,})(@)"), r"\1[REDACTED]\3"),
    (re.compile(rf"(?i)((?:{_CONTEXT_KEYWORDS})\s*[=:]\s*['\"]?)[A-Za-z0-9\-_\.+/!@#$%^&*(){{}}]{{8,}}"),
     r"\1[REDACTED]"),
)


def redact_text(text: str) -> str:
    """Return ``text`` with credentials replaced. Fails closed: on error nothing is returned."""
    try:
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return text
    except Exception:  # noqa: BLE001 - never journal or upload what could not be scrubbed
        return "[REDACTED:unavailable]"
