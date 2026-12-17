# Audit event origin

Every Guard audit event records where it came from: session id, device id,
hostname, OS, client and version, and source IP.

| Field | Hook events | Gateway requests |
|---|---|---|
| session | `hook_session_id` in the body | `x-conductai-session-id`, then `x-conduct-session-id`, then `x-claude-code-session-id` |
| hostname / OS | `hostname`, `os_info` | `x-conductai-hostname`, `x-conductai-os` |
| device | `device_id` | `x-conductai-device-id` |
| client + version | `ai_tool`, `client_version` | `User-Agent` (claude-cli, codex, copilot, cursor, SDKs), or `x-conduct-ai-tool` |
| source IP | transport (see below) | transport (see below) |

All values are client-supplied and untrusted: control characters are stripped
and each value is length-capped. They are display and filter metadata, never
used for authorization.

## Hash chain

Hash version 3 is unchanged. `hostname` and `os_info` were already in the v3
record (they were always NULL); they are now populated and stay covered, so a
writer that stores them must seal them (the gateway `record()` writer does).
`client_ip`, `device_id` and `client_version` are NOT hashed: they can be
cleared by retention or by turning the capture setting off without breaking
verification. Retention clears `hostname`, `os_info`, `client_ip` and
`device_id` together with the other archived payload fields, after the
verified archive segment is written.

## Source IP behind Render

On Render the API's TCP peer is Render's proxy, so the real client address is
the right-most `X-Forwarded-For` hop outside the proxy. The API reads that
header only when `TRUSTED_PROXY_CIDRS` is set; unset, it records the TCP peer
(Render's proxy address, which is useless as an origin).

Operator setting (declared in `render.yaml` with `sync: false` on the API and
gateway services):

- `TRUSTED_PROXY_CIDRS`: comma-separated CIDR(s) Render's proxy connects from,
  as the API sees it. Find the value from the `request.client.host` of normal
  requests (a private range such as `10.0.0.0/8`) and Render's networking
  docs. Do not set a range that includes untrusted callers.

Optional, only if Cloudflare is ever put in front of Render:

- `CLOUDFLARE_PROXY_CIDRS`: Cloudflare's published ranges
  (https://www.cloudflare.com/ips-v4 and https://www.cloudflare.com/ips-v6).
  When both settings are present, `CF-Connecting-IP` is honoured only if the
  TCP peer is in `TRUSTED_PROXY_CIDRS` and the address that reached Render is
  a Cloudflare address. With only `TRUSTED_PROXY_CIDRS`, `CF-Connecting-IP`
  from a trusted peer is also honoured.

Resolution order: verified `CF-Connecting-IP`, else the right-most
`X-Forwarded-For` hop outside `TRUSTED_PROXY_CIDRS`, else the TCP peer.

The `capture_client_ip` workspace setting (Guard settings, default on) turns
IP capture off per workspace; new events then store no IP.
