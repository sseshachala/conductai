"""Constants for gateway streaming reliability (#2685).

Kept separate from behaviour so operators can reason about defaults in one
place. Env overrides live on ``app.core.config.Settings``."""
from __future__ import annotations

# Timeouts (seconds). ``total`` comes from the published gateway profile's
# ``timeout_seconds``, raised to STREAM_TOTAL_TIMEOUT_FLOOR_SECONDS for bodies.
# Measured from the moment the response body iterator starts being consumed
# (upstream headers already received) for first-byte/idle, and from request
# start for total.
DEFAULT_FIRST_BYTE_TIMEOUT_SECONDS = 120.0
# Idle raised 120 -> 300: reasoning models can be silent for minutes between
# frames; first-byte stays 120 (headers already arrived, first frame is prompt).
DEFAULT_IDLE_TIMEOUT_SECONDS = 300.0
# Floor for the stream-body wall-clock cap. A profile's timeout_seconds
# (60-120s typical) bounds the wait for headers; a reply that keeps
# producing bytes may run much longer.
STREAM_TOTAL_TIMEOUT_FLOOR_SECONDS = 1800.0
# While a native tool stream is held for validation, send a protocol
# keep-alive this often so the client and the stream watchdog see bytes.
TOOL_STREAM_KEEPALIVE_SECONDS = 10.0
ANTHROPIC_PING_FRAME = b'event: ping\ndata: {"type": "ping"}\n\n'
SSE_COMMENT_KEEPALIVE = b": keepalive\n\n"

# Responses API SSE terminal event types. A stream that ends without one of
# these is truncated; the gateway must never invent ``response.completed``.
RESPONSES_TERMINAL_EVENTS = frozenset(
    {"response.completed", "response.failed", "response.incomplete", "error"}
)
RESPONSES_PATH_SUFFIXES = ("/responses",)

# Other protocols with explicit terminal-failure frames.
PROTOCOL_RESPONSES = "responses"
PROTOCOL_ANTHROPIC = "anthropic"
PROTOCOL_CHAT = "chat"
ANTHROPIC_PATH_SUFFIXES = ("/messages",)
CHAT_PATH_SUFFIXES = ("/chat/completions",)
# Anthropic terminal events: message_stop ends a message; error ends a failed stream.
ANTHROPIC_TERMINAL_EVENTS = frozenset({"message_stop", "error"})
# Documented Anthropic error type used for gateway-originated stream failures.
ANTHROPIC_ERROR_TYPE = "api_error"

# Failure classification (stable; used in logs, audit routing_meta, SSE body).
FAILURE_FIRST_BYTE_TIMEOUT = "first_byte_timeout"
FAILURE_IDLE_TIMEOUT = "idle_timeout"
FAILURE_TOTAL_TIMEOUT = "total_timeout"
FAILURE_UPSTREAM_ERROR = "upstream_stream_error"
FAILURE_TRUNCATED = "upstream_truncated"

FAILURE_MESSAGES = {
    FAILURE_FIRST_BYTE_TIMEOUT: "Upstream sent no data before the first-byte timeout.",
    FAILURE_IDLE_TIMEOUT: "Upstream stream stalled past the idle timeout.",
    FAILURE_TOTAL_TIMEOUT: "Stream exceeded the profile total timeout.",
    FAILURE_UPSTREAM_ERROR: "Upstream stream failed before completion.",
    FAILURE_TRUNCATED: "Upstream closed the stream without a terminal event.",
}

# Response headers (values are opaque ids, never secrets).
HEADER_REQUEST_ID = "X-Conduct-Request-Id"
HEADER_UPSTREAM_REQUEST_ID = "X-Conduct-Upstream-Request-Id"

# Headers read for correlation. Ingress ids are what proxies/CDNs stamp.
INGRESS_REQUEST_ID_HEADERS = ("x-request-id", "x-render-request-id", "cf-ray")
UPSTREAM_REQUEST_ID_HEADERS = ("x-request-id", "openai-request-id", "request-id")
MAX_CORRELATION_ID_LEN = 128

# Streaming health probe (no provider call, no charge).
HEALTH_PROBE_FRAMES = 3
HEALTH_PROBE_INTERVAL_SECONDS = 0.2

# #2686: streamed replies held for the response gate. Only workspaces with
# response rules that can block are held; everyone else streams unchanged.
STREAM_HOLD_MAX_BYTES = 8 * 1024 * 1024
STREAM_HOLD_BLOCK_ERROR_TYPE = "conduct_guard_response_block"
STREAM_HOLD_UNVERIFIED_ERROR_TYPE = "conduct_guard_response_unverified"
STREAM_HOLD_TOO_LARGE_MESSAGE = "Reply is too large for ConductGuard to check, so it was withheld."
OPERATION_ANTHROPIC_MESSAGES = "anthropic_messages"
OPERATION_OPENAI_RESPONSES = "openai_responses"
OPERATION_OPENAI_CHAT = "openai_chat_completions"
