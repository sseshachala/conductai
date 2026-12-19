# Adoption and protected-agent metrics

Story #2682 (`metrics_version` 3). Computed server-side from existing audit rows by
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
- **Seven-day retention** (UTC-day based since `metrics_version` 3): cohort = agents by the UTC day of their first live enforced event; retained = active again on a UTC day 7 to 13 days after that day. Only mature cohorts (first day at least 14 days before the window's last day) count; the rest are reported as `immature_agents_excluded`. Before version 3 the same rule was applied to exact timestamps, so figures can differ slightly from earlier baselines.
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

Every section reads one narrow projection of the workspace's events (`adoption_metrics_scan.py`), built with SQLAlchemy Core (no string-built SQL). Migration 0185 adds two indexes so that read is index-only and never detoasts the wide JSONB columns:

- `ix_guard_audit_events_adoption_cover` on `(workspace_id, ts)` including the projected columns.
- `ix_guard_audit_events_verification_marker`, a partial index on rows carrying the `routing_meta` verification marker, so synthetic rows are found without reading `routing_meta` for every row.

`decision_overhead_ms` needs `routing_meta.decision_ms`, which means fetching the wide row. It is computed over a deterministic hash sample of at most 5,000 live events in the window; `sampled` is true when the window held more. `tool_or_model_duration_ms` is exact.

Fixture (250k events, 1.6 GB table with several KB of JSONB on a share of rows, dead tuples, usage rows, 3,000 members, no new indexes versus 0185 applied):

| | weeks=1 | weeks=8 |
|---|---|---|
| before this change (merged code, no indexes) | 58 s | 68 to 77 s |
| new code, no indexes | 42 s | 36 to 89 s |
| new code with 0185 | 2.8 s | 2.8 to 3.8 s |

The scan CTE is `MATERIALIZED`, so the synthetic flag (session-prefix test, then the canary regex only on matching rows, the tool and decision lists and the marker join) is computed once per row instead of once per aggregate. On a production-sized workspace this cut the totals statement from 12.7 s to 4.3 s.

Responses are cached for 900 s per workspace and `weeks` (Redis when reachable, otherwise in-process). The response carries `computed_at` (when the figures were computed) and `cached` (true when served from the cache). The permission check runs before the cache lookup and the key includes the workspace id, so a tenant never reads another's entry. Redis failures are logged and treated as a miss.

A worker job (`adoption_metrics_prewarm.py`) recomputes the cache every 10 minutes for weeks 1 and 8, for each workspace with guard events in the last 7 days, one workspace at a time with workspace RLS set. A Redis lock keeps it to one instance per interval, and an error in one workspace is logged (`guard.adoption_metrics.prewarm`, with `workspace_id`, `outcome`, `total_ms`) and skipped. Pages read the prewarmed entry; a workspace outside the active set, or another `weeks` value, is computed on demand.

Each request also logs one `guard.adoption_metrics.section` line per section (`section`, `ms`, `result_size`, `workspace_id`), a `guard.adoption_metrics.computed` line with `total_ms`, and a `guard.adoption_metrics.cache` line with `outcome` (`hit`, `miss`, `redis_unavailable`). No other data is logged. Index builds use `CREATE INDEX CONCURRENTLY`; a large production table needs minutes and no write lock.

## Daily rollup (on by default)

Tables `guard_adoption_daily` (per workspace, UTC day, actor, surface, source: counts and first-event timestamps), `guard_adoption_user_daily` (funnel facts per member per day) and `guard_adoption_rollup_state` (backfill cursor). All three have row level security forced with the workspace policy. They are derived data and can be rebuilt from events.

- A worker job (`adoption_metrics_rollup_job.py`, Redis-locked, every 5 minutes) finalises closed UTC days from the cursor up to yesterday, at most 30 days per tick in total, committing the cursor after each day (resumable; finalising a day is delete-then-insert, so it is idempotent). Once per UTC day after 01:00 UTC it re-derives the last 2 closed days so late usage rows are picked up.
- With `GUARD_ADOPTION_ROLLUP_ENABLED` on (the default since parity was verified on 2026-12-19) and the workspace caught up through yesterday, the weekly active, conversion, retention, first-result, reliability and override figures read the rollup for closed days plus a raw aggregate of today's partial day. Latency and the inbox figures stay raw. If the cursor is behind, the raw path answers (`data_source` says which ran).
- Enable: roll out with the flag off and let the worker backfill (check `guard.adoption_metrics.rollup` lines, `days` per workspace). Run `python -m app.modules.guard.adoption_metrics_rollup_parity <workspace_uuid> 8` against the live database; it must print `parity OK` (the tool pins one `as_of` for both paths). Roll back by setting `GUARD_ADOPTION_ROLLUP_ENABLED=false` on the API and worker.

## Known gaps

- Installation is not stored on ordinary hook events (only on canary events), so an agent is (actor, surface), not (identity, installation). Persisting it would need a schema change and an ingest change.
- Fail-open occurrences are counted only in Prometheus (`GUARD_ENGINE_ERRORS`), not in the database, so no fail-open rate is reported. Persisting them is a separate change.
- Gateway `decision_overhead_ms` covers the prompt policy gate only; the response gate and tool-stream gate are not included. Rows written before this change have no decision sample.
- No web page yet; the endpoint and script are the consumers.
