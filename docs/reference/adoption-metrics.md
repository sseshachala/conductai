# Adoption and protected-agent metrics

Story #2682. Computed server-side from existing audit rows by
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
- **Latency**: p50/p95 of client-reported `duration_ms` on live enforced events, per source.
- **Reliability**: `error` decisions over enforced plus error; durable-audit rows in `orphaned` or `expired` state over rows with a lifecycle; the configured `fail_mode`.

## Consent and privacy

No new events and no new trackers. Only the workspace's own audit rows are read. The opt-in CLI telemetry table is never read, so opting out changes nothing here. `conduct scan` stays anonymous and sends nothing.

## Known gaps

- Installation is not stored on ordinary hook events (only on canary events), so an agent is (actor, surface), not (identity, installation). Persisting it would need a schema change and an ingest change.
- `duration_ms` is client-reported and not guaranteed to be decision-only latency; gateway receipts are not yet included.
- Fail-open occurrences are counted only in Prometheus (`GUARD_ENGINE_ERRORS`), not in the database.
- No web page yet; the endpoint and script are the consumers.
