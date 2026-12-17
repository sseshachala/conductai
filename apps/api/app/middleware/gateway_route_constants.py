"""Constants for the gateway-host route allowlist (see gateway_routes.py).

The delegator-gateway Render service runs the same image as delegator-api, but
its hostname (gateway.conductai.ai) is exempted from some WAF injection rules
because LLM prompts contain code. Only what must live on that hostname is
allowlisted; everything else belongs on the main API hostname.
"""
from __future__ import annotations

ENV_MODE = "GATEWAY_HOST_ROUTE_MODE"
# Operator escape hatch: comma-separated extra prefixes, e.g. "/guard/foo,/bar".
ENV_EXTRA_PREFIXES = "GATEWAY_HOST_ROUTE_EXTRA_PREFIXES"

MODE_OFF = "off"
MODE_REPORT = "report"
MODE_ENFORCE = "enforce"
VALID_MODES = frozenset({MODE_OFF, MODE_REPORT, MODE_ENFORCE})

# Segment-aware prefixes: "/mcp" matches "/mcp" and "/mcp/x", never "/mcp-servers".
GATEWAY_ALLOWED_PREFIXES: tuple[str, ...] = (
    # LLM proxy routes: conduct-cli, install.sh, SDKs, apps/web gateway-profile
    # "how to use" URLs (NEXT_PUBLIC_GATEWAY_URL), conduct-nemo-guard.
    "/gateway/v1",
    # Render health check (healthCheckPath) and liveness/readiness probes.
    "/health",
    "/live",
    "/ready",
    # Hosted MCP (app/mcp/http.py): conduct-cli SAAS_MCP, MCP clients, and the
    # guard_check action gate used by conduct-agent-guard / conduct-litellm-guard
    # (they POST {CONDUCT_API_URL}/mcp).
    "/mcp",
    # RFC 9728 protected-resource metadata for /mcp (MCP clients).
    "/.well-known/oauth-protected-resource",
    # RFC 8414 authorization-server metadata (MCP clients probing this host).
    # The OAuth issuer/authorize/token/register endpoints live on the API host
    # (CONDUCT_OAUTH_ISSUER), so /oauth/* and /token are deliberately NOT listed.
    "/.well-known/oauth-authorization-server",
)

LOG_EVENT_NOT_ALLOWLISTED = "gateway.route_not_allowlisted"
# Path templates keep at most this many leading segments; the rest becomes "*".
LOG_TEMPLATE_MAX_SEGMENTS = 2
LOG_SEGMENT_MAX_LEN = 32
NOT_FOUND_BODY = b'{"detail":"Not Found"}'
