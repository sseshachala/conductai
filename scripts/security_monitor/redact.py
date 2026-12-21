"""Redaction for every string that leaves the monitor (logs, summary, Slack)."""
from __future__ import annotations

import re

from constants import MESSAGE_MAX_CHARS, REDACTED

_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Slack incoming-webhook URLs and any hooks.slack.com path.
    re.compile(r"https?://hooks\.slack\.com/\S+", re.IGNORECASE),
    # Authorization header values.
    re.compile(r"(?i)\b(bearer|token|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    # GitHub tokens (classic, fine-grained, app, OAuth).
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    # Slack tokens.
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{8,}\b"),
    # Common API key shapes (Conduct, Anthropic, OpenAI, Clerk, Stripe).
    re.compile(r"\b(sk|pk|rk|whsec|cnd)[-_][A-Za-z0-9_-]{12,}\b"),
    # Credentials embedded in URLs: scheme://user:pass@host
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+@"),
    # Query-string secrets.
    re.compile(r"(?i)([?&](?:token|key|secret|sig|signature|code)=)[^&\s]+"),
)


def _sub(pattern: re.Pattern[str], text: str) -> str:
    if pattern.groups and pattern.pattern.startswith("(?i)(["):
        return pattern.sub(lambda m: m.group(1) + REDACTED, text)
    return pattern.sub(REDACTED, text)


def redact(text: object, secrets: tuple[str, ...] = ()) -> str:
    """Return ``text`` with known secret shapes and explicit ``secrets`` removed.

    Output is also truncated so a full response body can never be echoed.
    """
    out = str(text)
    for value in secrets:
        if value and len(value) >= 4:
            out = out.replace(value, REDACTED)
    for pattern in _PATTERNS:
        out = _sub(pattern, out)
    if len(out) > MESSAGE_MAX_CHARS:
        out = out[:MESSAGE_MAX_CHARS] + " ...[truncated]"
    return out
