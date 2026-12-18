# Gateway prompt gate: redaction and new-content evaluation

The gateway sees the full replayed conversation on every request. To avoid a permanently blocked session once matching text enters the history:

1. **Credential rules redact.** Rules with `redact: true` (for example `proxy-no-credential-leak`, `conduct-base` 2.21.0) replace each match anywhere in the outgoing body with `[REDACTED:<kind>]` and forward the request. Deterministic, so provider prompt caching stays stable. Audit decision `redacted`, with `routing_meta.redaction` holding counts per kind. The secret is never audited or logged. Streaming responses are not touched.
2. **Block and approval rules scan new content only.** New content is every message after the last assistant message (or Responses input items after the last assistant/`function_call`/`reasoning` item). The system prompt and `instructions` are excluded; tool descriptions are still scanned for rules that opt in. The first gateway request of a session (no earlier non-blocked gateway audit row for the session id, or no session id) is scanned whole, once. Warn and audit rules keep scanning the whole body.

Code: `apps/api/app/guard/redaction.py`, `apps/api/app/guard/new_content.py`, `apps/api/app/modules/guard/gateway_phase_policy.py`. Rule reference: `docs/reference/guard-rule-packs.md`.

Redact rules are re-evaluated by the normal matcher on the redacted body (new-content semantics); unicode-obfuscated credentials that redaction cannot rewrite therefore still block.

## Per-target re-check (X1)

After ingress, the v2 dispatcher re-evaluates prompt rules once per routing target so rules keyed on the real target model or provider still apply (`_build_policy_check` in `apps/api/app/modules/guard/gateway_v2_plan.py`). That check uses the same inputs as ingress, with only model and provider differing:

- Body: `st.body` after redaction, so redact rules see already-rewritten content.
- Content scope: `st.new_content_body`, stored at ingress together with the first-request decision (`None` = first request, scanned whole). After redaction it is re-derived from the redacted body. The session lookup is not repeated per target.

Before this, the per-target check scanned the whole replayed body, so a credential in old history produced a 451 from every target ("All Gateway v2 targets refused") even though ingress had allowed the request.

Other prompt-rule evaluations after ingress, for reference: the stream tool-call check (`_build_stream_tool_policy_check`) and the response gate use `gate="response"` over the model reply only, so they never see request history. Federation `delegated_policy_check` rechecks the delegation, not prompt rules. The in-process `guarded_completion` helpers in `apps/api/app/guard/gateway.py` and `gateway_stream.py` build a fresh single-call body with no session history.
