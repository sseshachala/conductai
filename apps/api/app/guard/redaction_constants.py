"""Constants for gateway prompt redaction (rule flag ``redact: true``)."""
from __future__ import annotations

import re

# Rule flag: a block/approval rule with ``redact: true`` rewrites matches in the
# outgoing request instead of refusing the request.
REDACT_RULE_FLAG = "redact"
REDACT_ACTIONS = ("block", "approval")

PLACEHOLDER_TEMPLATE = "[REDACTED:{kind}]"
FALLBACK_KIND = "credential"
AUDIT_DECISION_REDACTED = "redacted"
ROUTING_META_KEY = "redaction"

# Top-level request fields that carry model-visible text. Everything below them
# (message content, tool_use input, tool_result content, Responses items) is walked.
REDACT_TOP_LEVEL_FIELDS = ("system", "messages", "input", "instructions", "prompt")
# Structural keys whose string values are identifiers/binary, never prose.
REDACT_SKIP_KEYS = frozenset({
    "type", "role", "id", "tool_use_id", "tool_call_id", "call_id", "name",
    "model", "data", "signature", "media_type", "image_url", "url",
})
MAX_WALK_DEPTH = 32

# First match wins; applied to the matched text to derive the kind label.
KIND_CLASSIFIERS: tuple[tuple[str, "re.Pattern[str]"], ...] = tuple(
    (kind, re.compile(pattern, re.IGNORECASE))
    for kind, pattern in (
        ("postgres_url", r"^postgres(?:ql)?://"),
        ("mysql_url", r"^mysql://"),
        ("stripe_live_key", r"^sk_live_"),
        ("anthropic_key", r"^sk-ant-"),
        ("aws_access_key", r"^AKIA"),
        ("github_token", r"^ghp_"),
        ("env_assignment", r"^[A-Z_]+[ \t]*="),
    )
)
