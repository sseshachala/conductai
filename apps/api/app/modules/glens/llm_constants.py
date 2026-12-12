"""Constants for Lens LLM error mapping and provider fallback."""
from __future__ import annotations

# Error categories (stable identifiers; also used in structured logs).
CAT_RATE_LIMIT = "rate_limit"
CAT_AUTH = "auth"
CAT_UNAVAILABLE = "unavailable"
CAT_CONFIG = "config"
CAT_GUARD = "guard_block"
CAT_UNKNOWN = "unknown"

# Categories that justify trying another configured provider.
FALLBACK_CATEGORIES = frozenset({CAT_RATE_LIMIT, CAT_AUTH, CAT_UNAVAILABLE})

MSG_RATE_LIMIT = (
    "Lens's AI provider for this workspace is rate-limited or out of quota. "
    "Try again shortly, or ask a workspace admin to check provider billing or "
    "switch the preferred provider in Settings → LLM Model Primitives."
)
MSG_AUTH = (
    "Lens's AI provider rejected the API key for this workspace. "
    "Ask a workspace admin to update the provider key in Settings → Vault."
)
MSG_UNAVAILABLE = (
    "Lens's AI provider is temporarily unavailable. Please try again in a moment."
)
MSG_UNKNOWN = "Lens hit an unexpected error. Reference: {ref}"
MSG_TIMEOUT = "Request timed out. Please try again."

# Deterministic fallback order; providers present in the tier map but not
# listed here are tried afterwards in alphabetical order.
FALLBACK_PROVIDER_ORDER: tuple[str, ...] = ("anthropic", "openai")

# Provider-agnostic routing tier Lens uses.
LENS_ROUTING_PREFERENCE = "balanced"

STATUS_RATE_LIMIT = frozenset({429})
STATUS_AUTH = frozenset({401, 403})
