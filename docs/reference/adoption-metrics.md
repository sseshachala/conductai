# Adoption and protected-agent metrics

Story #2682 (`metrics_version` 2). Computed server-side from existing audit rows by
`apps/api/app/modules/guard/adoption_metrics.py`; constants in
`adoption_metrics_constants.py`. Read-only, metadata-only: the output holds counts,
rates and percentiles, never user ids, emails, identity ids or content.

## Access

- Endpoint: `GET /guard/metrics/adoption?weeks=8` (1 to 26), permission `guard.activity.view_all` (security, admin). Scoped to the caller's workspace. There is no org-wide aggregate because no platform-admin role exists.
- Owner baseline run, from `apps/api` with the production `DATABASE_URL` set: `python -m app.modules.guard.adoption_metrics <workspace_uuid> [weeks]`. Production baselines are run by the owner; none are checked in. Targets are tracked privately and are not in this repository.

## Definitions

Weeks are ISO weeks (Monday start, UTC).

- **Synthetic event**: `hook_session_id` matches the reserved canary pattern (`c0de5afe-...`, `verification.py`), or `routing_meta` has a `verification` key, or `ai_tool = 'guard.verify'`, or `decision = 'verify_run'`. This is the marker #2696 sets; later verification features must reuse it.
- **Enforced decision**: `decision` in `allowed, blocked, warned, approval_pending, approved, rejected`.
- **Agent**: distinct `(COALESCE(agent_identity_id, clerk_user_id), ai_tool)`. Events with neither are counted as `unattributed_events` and never as agents.
- **Weekly active protected agents**: agents with at least one non-synthetic enforced decision in the week, counted once per week. `synthetic_agents` reports agents seen only through synthetic events, so verification is visible but never inflates usage.
- **First result**: seconds from workspace creation to the first synthetic verification, first live enforced decision and first live block.
- **Conversion** (members): `signed_up` = active member configs; `installed` = members with any hook event (synthetic included); `protected` = members with a live enforced decision. Rates are stage ratios, null when the denominator is 0.
- **Seven-day retention**: cohort = agents by first live enforced event; retained = active again in days 7 to 13 after the first event. Only mature cohorts (first event at least 14 days before the window end) count; the rest are reported as `immature_agents_excluded`.
- **False positives**: of inbox findings first seen in the window, the share resolved with reason `false_positive`. Also `approved_overrides` over blocked/approved/rejected decisions.
- **Latency** (`latency`, one row per week and source). Two distributions, never blended, each with `samples`, `p50_ms`, `p95_ms` (null when there are no samples):
  - `decision_overhead_ms`: Guard's own policy evaluation time. Hook: the CLI pre-tool hook times `check_policy` and posts `decision_ms` (the CLI release that follows 0.23.0; older CLIs contribute no sample). Gateway: the pre-dispatch prompt policy phase, measured server-side. Both are stored in `routing_meta.decision_ms`. Excludes network, approval waits and model dispatch.
  - `tool_or_model_duration_ms`: how long the tool or model call itself ran (`duration_ms`: tool run time for hooks, whole request time for the gateway). This is not Guard overhead.
  Only live enforced events count. Read `samples` before trusting a percentile.
- **Reliability**: `error` decisions over enforced plus error; durable-audit rows in `orphaned` or `expired` state over rows with a lifecycle; `fail_closed_unavailable_blocks` (hook blocked a call because Guard was unreachable with no cached policy, rule `guard-unavailable`); `tool_timeouts` and `tool_timeout_rate` (tool calls reported as `timeout`; these are tool timeouts, not enforcement failures); the configured `fail_mode`.
- **False positives**: two proxies, because no single ground truth exists. `marked_false_positive` is the share of inbox findings (first seen in the window) a human resolved as `false_positive`. `approved_overrides` over blocked, approved and rejected decisions is the share of gated calls a human let through after a block; it overstates false positives when approvals are legitimate. Neither is a precision measurement.

## Consent and privacy

Metadata only. The queries read decision, rule outcome, timestamps, source, surface, actor id, session marker, durations and counts. They never read prompt, tool input, rule message, result summary or email columns (a test fails if those names enter the module). Output is aggregate counts and percentiles.

Consent: these figures come from the workspace's own enforcement audit rows, which exist for governance and are not product telemetry, so the opt-in CLI telemetry (`/telemetry/events`) is never read and opting out neither adds nor removes anything here. `conduct scan` stays anonymous and sends nothing. `decision_ms` is a number the hook adds to an event it already sends.

## Performance

`weeks=8` on a 300k-event, 6,000-user, 24,000-agent local fixture: 14.1 s before, 2.3 s after. The seven-day retention query was quadratic (a correlated `EXISTS` per agent) and is now one window-function pass. No new index or rollup table was needed: the planner scans most of the table for an 8-week window, so an index does not help that case.

## Known gaps

- Installation is not stored on ordinary hook events (only on canary events), so an agent is (actor, surface), not (identity, installation). Persisting it would need a schema change and an ingest change.
- Fail-open occurrences are counted only in Prometheus (`GUARD_ENGINE_ERRORS`), not in the database, so no fail-open rate is reported. Persisting them is a separate change.
- Gateway `decision_overhead_ms` covers the prompt policy gate only; the response gate and tool-stream gate are not included. Rows written before this change have no decision sample.
- No web page yet; the endpoint and script are the consumers.
