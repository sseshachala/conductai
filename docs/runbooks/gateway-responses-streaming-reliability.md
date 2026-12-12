# Gateway Responses streaming reliability (#2685)

Scope: the OpenAI Responses (Codex) streaming path through the Conduct gateway
(`/gateway/v1/openai/v1/responses`, `stream=true`). Other streaming operations keep their
previous abort-on-failure behaviour.

## Reconciliation (before this change)

| Behaviour | State on main |
|---|---|
| Total deadline | Implemented: profile `timeout_seconds` (60 default; 300 set manually for Codex), enforced per chunk in `gateway_v2_stream.py`. |
| First-byte / idle timeout | Missing. A stall ran until the total deadline. |
| Terminal event on failure | Missing. Timeout/upstream error raised inside the ASGI body, so the client saw a dropped connection ("stream disconnected before completion"). |
| Truncated upstream stream | Not detected; looked like a clean success to audit. |
| Client disconnect cleanup | Present, but settlement awaits ran unshielded after cancellation and could be re-cancelled. |
| Request-id correlation | `X-Conduct-Request-Id` (server id) existed; client `X-Request-Id` stored in audit; no upstream id, no ingress id in logs. |
| Streaming health | Only `/live` and `/ready` (process / DB / Redis). |
| Retries | Coordinator may fail over only before response headers; nothing retries after body bytes. Unchanged. |

## Timeouts

| Timeout | Source | Default | Meaning |
|---|---|---|---|
| total | gateway profile `timeout_seconds` | profile value | Wall clock from request start. |
| first-byte | `GATEWAY_STREAM_FIRST_BYTE_TIMEOUT_SECONDS` | 120 | Headers received, no body chunk. |
| idle | `GATEWAY_STREAM_IDLE_TIMEOUT_SECONDS` | 120 | Gap between body chunks. |

`0` disables first-byte/idle (total still applies). Each wait is also capped by the remaining
total. Constants: `app/modules/guard/gateway_stream_constants.py`; logic:
`app/modules/guard/gateway_stream_guard.py`. Verify the live revision with
`list_gateway_v2_revisions` / `get_gateway_v2_profile` that `timeout_seconds` is the intended
published value; a profile timeout is a mitigation, not proof of reliability.

## Terminal-event semantics (Responses)

* Upstream sent `response.completed`, `response.failed`, `response.incomplete` or `error`: bytes
  pass through untouched; nothing is appended.
* Timeout (first-byte/idle/total), upstream transport error, or upstream closing without any
  terminal event: the gateway emits one `response.failed` SSE frame with
  `response.error.code` in `first_byte_timeout | idle_timeout | total_timeout |
  upstream_stream_error | upstream_truncated`, then ends the body cleanly. Messages are fixed
  strings; exception text is never sent to the client.
* The gateway never emits `response.completed` itself.
* Client disconnect: no frame (nobody is listening); upstream request is closed and cleanup runs.
* Failures before any body byte (upstream 4xx/5xx/429, connect failure before headers) are
  returned as JSON errors with the proper status by the existing coordinator path; app-level
  unhandled errors return JSON (`unhandled_exception_handler`). HTML 502/504 bodies come from the
  ingress/proxy, not the app.
* No retry after bytes were sent. Recovery is the client's (Codex resubmits).

## Cleanup (exactly once)

Policy/audit finalize, receipt write, budget reservation settle and durable-lease close run in a
single shielded cleanup guarded by a once-flag, on success, failure, timeout and cancellation.
Audit rows carry `execution_status` (`ok|timeout|error|interrupted`) and `routing_meta.stream_failure`.

## Correlation ids

| Id | Where |
|---|---|
| Ingress (`X-Request-Id`, `X-Render-Request-Id`, `CF-Ray`) | `http.request` log (`ingress_request_id`), audit `routing_meta.ingress_request_id`, `gateway.stream.failed` log. |
| Gateway request id | Response header `X-Conduct-Request-Id`; audit `request_id`; receipts are keyed by it. |
| Upstream (`x-request-id`/`openai-request-id`) | Response header `X-Conduct-Upstream-Request-Id`; audit `routing_meta.upstream_request_id`; logs. |
| Receipt id | Receipts are keyed by the gateway request id (written after the stream ends, so not a header). |

Triage: client reports a disconnect with a time and an ingress/Render id -> search logs for
`ingress_request_id` -> read `gateway.stream.failed` (`failure`, `bytes_sent`, `elapsed_ms`). If
no `gateway.stream.failed` and no `http.request` line exists, the proxy dropped it before the app.

## Health: liveness vs streaming

`/live`, `/health`, `/ready` do not prove streams survive. `GET /health/stream` returns a short
SSE (3 chunks, 0.2s apart, terminal `response.completed` with `"probe":true`), no provider call,
no charge, no DB. Probe through the public hostname and assert the terminal event arrives; a 200
with a truncated body means the proxy chain is cutting streams.

## Rollout / rollback

1. Deploy to staging; run `GET /health/stream` through the ingress; run a Codex Responses request
   with a reasoning-heavy prompt.
2. Production: keep profile `timeout_seconds` as published; defaults of 120s first-byte/idle sit
   inside it. If legitimate reasoning pauses exceed 120s, raise the env vars (no deploy needed
   beyond restart) rather than the profile.
3. Rollback: set both env vars to `0` (disables first-byte/idle; total and terminal-event
   handling remain) or redeploy the previous image. No schema changes, no migrations.

## Verification and measurements

Tests: `apps/api/tests/guard/test_gateway_stream_reliability.py` (bounded, fake upstream:
long-running, slow first byte, idle stall, total timeout, truncated, mid-stream and pre-byte
upstream errors, proxy failure, client disconnect, once-only cleanup, no `response.completed` on
failure). Measured production results (disconnect rate before/after, p99 stream duration) are not
collected here; capture them after rollout from `gateway.stream.failed` log counts by `failure`
and audit rows with `routing_meta.stream_failure`. Bounded live acceptance requires explicit
authorization and was not run.

## Remaining scope

Upstream-side keepalive comments for long silent reasoning; client-side resume (Responses
`background` + `starting_after`); tool-gate frames use chat-shaped errors on Responses.
