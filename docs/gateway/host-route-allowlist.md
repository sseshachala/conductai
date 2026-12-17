# Gateway hostname route allowlist

`gateway.conductai.ai` (the `delegator-gateway` Render service) runs the same
image as the API, and its hostname is exempted from some WAF injection rules
because LLM prompts contain code. To keep that exemption narrow, the service can
serve only the routes that must live on that hostname.

Controlled by `GATEWAY_HOST_ROUTE_MODE` (default `off`; set only on
`delegator-gateway`, never on `delegator-api` or the worker):

| Mode | Non-allowlisted path |
|---|---|
| `off` | no-op |
| `report` | served normally; logs `gateway.route_not_allowlisted` (info) with `method`, `path_template`, `mode` |
| `enforce` | `404 {"detail":"Not Found"}` |

Logs never include query strings, headers, bodies or identifier-like segments
(`path_template` keeps at most two literal leading segments, then `*`).

## Allowlist (`apps/api/app/middleware/gateway_route_constants.py`)

Segment-aware prefixes (`/mcp` does not match `/mcp-servers`).

| Prefix | Used by |
|---|---|
| `/gateway/v1` | LLM proxy: conduct-cli, install.sh, SDK base URLs, web gateway-profile URLs, conduct-nemo-guard |
| `/health`, `/live`, `/ready` | Render health check and probes |
| `/mcp` | hosted MCP (conduct-cli `SAAS_MCP`, MCP clients) and the `guard_check` gate (`POST /mcp`) used by conduct-agent-guard and conduct-litellm-guard |
| `/.well-known/oauth-protected-resource` | MCP client discovery (RFC 9728) |
| `/.well-known/oauth-authorization-server` | MCP client discovery (RFC 8414) |

OAuth `/oauth/*` and `/token` are not allowlisted: the issuer is the API host
(`CONDUCT_OAUTH_ISSUER`). If a deployment sets the issuer to the gateway host,
add `/oauth` via `GATEWAY_HOST_ROUTE_EXTRA_PREFIXES` (comma-separated).
`/docs`, `/redoc`, `/openapi.json` are not allowlisted.

## Rollout

1. Deploy with `GATEWAY_HOST_ROUTE_MODE=report` (set in `render.yaml`).
2. After a day, search delegator-gateway logs for `gateway.route_not_allowlisted`.
   Expect only scanner noise. Any real client path means add it to the
   allowlist (or move that client to the API host) before enforcing.
3. Set `GATEWAY_HOST_ROUTE_MODE=enforce` on delegator-gateway in the Render
   dashboard (a Blueprint sync does not overwrite a dashboard-set value).
4. Roll back by setting the variable to `report` or `off`.
