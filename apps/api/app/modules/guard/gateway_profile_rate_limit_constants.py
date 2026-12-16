"""Constants for profile and agent tokens-per-minute admission (#2689)."""
from __future__ import annotations

# Largest output allowance one request reserves at admission. Coding clients
# send max_tokens of 32k-128k on every call; reserving all of it made a few
# concurrent sessions exhaust a shared cap they never spent. Settlement
# charges the real output afterwards, so a longer reply is still counted.
OUTPUT_RESERVE_MAX_TOKENS = 8192

# Operations whose usage reports cache reads separately and whose provider
# leaves cache reads out of input rate limits (Anthropic Messages).
CACHE_READ_EXEMPT_OPERATIONS = frozenset({"anthropic_messages"})
