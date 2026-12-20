"""Constants for the probe-burst 4xx limiter (see probe_burst.py)."""
from __future__ import annotations

# Only these statuses indicate probing; 400/409/429 and 5xx never count.
COUNTED_STATUSES = frozenset({401, 403, 404, 405, 410, 422})

# Segment-aware prefixes that bypass counting AND blocking. Gateway 403/451 are
# policy decisions (product behaviour), health probes come from the load balancer.
EXEMPT_PREFIXES: tuple[str, ...] = ("/gateway", "/health", "/ready")

REDIS_KEY_PREFIX = "probe_burst"
REDIS_SOCKET_TIMEOUT_SECONDS = 0.25
PATH_SAMPLE_MAX = 10          # distinct path templates kept for the log/alert
PATH_SET_MAX = 50             # hard cap on tracked distinct templates per window
CLIENT_KEY_HEX_LEN = 16       # sha256 prefix of the client IP (never the raw IP)
REDIS_WARN_INTERVAL_SECONDS = 60.0  # throttle for the "redis unavailable" warning

LOG_EVENT_DETECTED = "security.probe_burst_detected"
LOG_EVENT_REDIS_DOWN = "security.probe_burst_redis_unavailable"
LOG_EVENT_NO_IP = "security.probe_burst_no_safe_client_ip"
LOG_EVENT_ALERT_FAILED = "security.probe_burst_alert_failed"

ALERT_SURFACE = "probe_burst"
BLOCKED_BODY = b'{"detail":"Too many failed requests. Try again later."}'

# Shape-only diagnostics when no client key can be derived (names, never values).
DIAG_IP_HEADERS: tuple[str, ...] = (
    "x-forwarded-for", "cf-connecting-ip", "true-client-ip", "x-real-ip", "forwarded",
)
DIAG_HOPS_MAX = 5
