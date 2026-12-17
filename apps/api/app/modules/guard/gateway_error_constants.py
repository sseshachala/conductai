"""Constants for provider-native gateway error bodies (#2689)."""
from __future__ import annotations

from app.modules.guard import gateway_stream_constants as SC

FAMILY_ANTHROPIC = "anthropic"
FAMILY_OPENAI = "openai"

OPERATION_ANTHROPIC = SC.OPERATION_ANTHROPIC_MESSAGES
OPERATION_OPENAI_CHAT = SC.OPERATION_OPENAI_CHAT
OPERATION_OPENAI_RESPONSES = SC.OPERATION_OPENAI_RESPONSES
ANTHROPIC_OPERATIONS = frozenset({SC.OPERATION_ANTHROPIC_MESSAGES, "anthropic_count_tokens"})
OPENAI_OPERATIONS = frozenset({SC.OPERATION_OPENAI_CHAT, SC.OPERATION_OPENAI_RESPONSES})

KIND_RATE_LIMIT = "rate_limit"
KIND_UNAVAILABLE = "unavailable"

# Anthropic documents rate_limit_error (429) and api_error (5xx).
ANTHROPIC_TYPES = {KIND_RATE_LIMIT: "rate_limit_error", KIND_UNAVAILABLE: "api_error"}
# OpenAI: (type, code). Rate limits use code rate_limit_exceeded.
OPENAI_TYPES = {
    KIND_RATE_LIMIT: ("requests", "rate_limit_exceeded"),
    KIND_UNAVAILABLE: ("server_error", "service_unavailable"),
}

HEADER_RULE = "X-Conduct-Rule"
