# Gateway prompt gate: redaction and new-content evaluation

The gateway sees the full replayed conversation on every request. To avoid a permanently blocked session once matching text enters the history:

1. **Credential rules redact.** Rules with `redact: true` (for example `proxy-no-credential-leak`, `conduct-base` 2.21.0) replace each match anywhere in the outgoing body with `[REDACTED:<kind>]` and forward the request. Deterministic, so provider prompt caching stays stable. Audit decision `redacted`, with `routing_meta.redaction` holding counts per kind. The secret is never audited or logged. Streaming responses are not touched.
2. **Block and approval rules scan new content only.** New content is every message after the last assistant message (or Responses input items after the last assistant/`function_call`/`reasoning` item). The system prompt and `instructions` are excluded; tool descriptions are still scanned for rules that opt in. The first gateway request of a session (no earlier non-blocked gateway audit row for the session id, or no session id) is scanned whole, once. Warn and audit rules keep scanning the whole body.

Code: `apps/api/app/guard/redaction.py`, `apps/api/app/guard/new_content.py`, `apps/api/app/modules/guard/gateway_phase_policy.py`. Rule reference: `docs/reference/guard-rule-packs.md`.

Redact rules are re-evaluated by the normal matcher on the redacted body (new-content semantics); unicode-obfuscated credentials that redaction cannot rewrite therefore still block.
