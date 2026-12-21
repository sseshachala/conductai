"""Limits for anonymous (pre-auth) endpoints."""
from __future__ import annotations

REDIS_PREFIX = "anonlimit"
WINDOW_SECONDS = 3600
IP_HASH_HEX_LEN = 24

# Per client IP per hour.
DCR_REGISTER_PER_HOUR = 20
ADMIN_APPROVE_PER_HOUR = 10

ADMIN_SECRET_MIN_LEN = 32
REDIRECT_URI_MAX_LEN = 2048
SHARE_TOKEN_MAX_LEN = 64
TELEMETRY_CONTEXT_MAX_BYTES = 8192
TELEMETRY_CONTEXT_MAX_KEYS = 50

RATE_LIMITED_EVENT = "security.anon_rate_limited"
