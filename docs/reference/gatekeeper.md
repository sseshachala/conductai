# Gatekeeper detectors

Platform-level detectors that watch Conduct's own live site, added after the
2026-12-20/21 incidents (forged Clerk webhooks; disposable-inbox trial abuse;
NUL-byte fuzzing). Not customer-facing; Sentinel (E07) is the customer product.

## How it runs

- The worker thread `gatekeeper` calls `runner.run_once` every
  `GATEKEEPER_INTERVAL_SECONDS` (default 300).
- Each rule in `apps/api/app/modules/gatekeeper/rules/` registers with
  `@rule("<id>", "<description>")` and returns `Finding`s. A failing rule logs
  `gatekeeper.rule_error` and the rest still run.
- Every finding logs `gatekeeper.finding`. Findings at `warning` or above are
  sent once per fingerprint per `GATEKEEPER_DEDUPE_SECONDS` (default 3600) to
  the platform Slack alert channel (`SLACK_BOT_TOKEN` +
  `CONDUCT_INTERNAL_ALERT_SLACK_CHANNEL` on the worker; log-only otherwise).
- The API middleware `RequestMetricsMiddleware` writes per-minute HTTP
  counters to Redis (`gatekeeper:http:<epoch_minute>`: total; per status and
  per method + route template for 4xx/5xx). No IPs, query strings or bodies.
  Rules read them with `ctx.http_counts(minutes)`.
- `GATEKEEPER_ENABLED=false` stops both the counters and the detector loop.

## Writing a rule

- Stable `fingerprint` per ongoing issue (for example rule id + domain + hour).
- No secrets, tokens, raw IPs or full email addresses in `detail`/`evidence`:
  domains, counts, ids, hashed keys only.
- Queries run across workspaces; RLS-forced tables need a per-workspace
  `set_config('app.current_workspace', ...)`, so prefer non-RLS tables or
  aggregate per workspace.
- Thresholds go in a constants module and are overridable by settings.

## Phase 3: adaptive baselines

Fixed thresholds miss slow-burn abuse and alert on normal peaks. Phase 3
compares hourly platform metrics with their own history.

### Store (`gatekeeper/baseline.py`)

- One sample per metric per UTC hour bucket, written to two Redis hashes
  (field = bucket epoch): `gatekeeper:baseline:<metric>:how:<slot>` for the
  hour-of-week slot (0-167, Monday 00:00 UTC = 0, kept 35 days) and
  `gatekeeper:baseline:<metric>:recent` (kept 8 days). Old fields are pruned
  on write; keys carry TTLs.
- `record` is `HSET` on the bucket epoch, so re-recording a bucket overwrites
  rather than double counts.
- `assess(redis, metric, value, now)` excludes the bucket being assessed and
  uses the median of prior samples from the first method with enough history:
  1. `hour_of_week`: same slot in prior weeks, >= 3 samples (3 weeks of data);
  2. `hour_of_day`: same UTC hour in the last 7 days, >= 3 samples;
  3. `recent_hours`: any hour in the last 48 hours, >= 24 samples;
  4. `cold_start`: otherwise. Score is 0 and no anomaly is claimed.
- `score = (value - expected) / spread`, where
  `spread = max(1.4826 * MAD, sqrt(expected), 0.25 * expected, 1)`.
  MAD is a robust sigma estimate; the `sqrt` (Poisson) floor stops a steady
  count series from turning +1 into an infinite score; the 25% relative floor
  covers small-sample MAD, so for large counts a score of 4 means at least
  2x expected.
- Redis missing or failing: `record` returns False, `assess` returns None,
  rules emit nothing.

### Rules (`rules/anomaly.py`)

| Rule | What | Default | Severity |
|------|------|---------|----------|
| `anomaly.metric_spike` | Last complete hour of each metric above baseline | score > 4 and value >= per-metric floor | warning; critical at score >= 10 and value >= 2x floor |
| `anomaly.traffic_drop` | Last 15 min of `http_total`, scaled to an hourly rate, <= 10% of expected | only when expected >= 240/hour and not cold start | warning |

Metrics and hourly floors: `http_total` (1000), `http_4xx` (200), `http_5xx`
(25), `http_401_403` (100) from the HTTP counters;
`new_workspaces_per_hour` (10) from `workspaces.created_at`;
`new_agent_identities_per_hour` (20) from `agent_identities.created_at`;
`gateway_requests_per_hour` (1000) from `guard_audit_events` rows with
source `gateway`/`proxy` (no RLS; counted per workspace via a lateral join on
the `(workspace_id, source, ts)` index).

Each run records any metric not yet stored for the last complete hour, then
assesses it. Values already recorded are reused, so the DB is queried once
per metric per hour even though the loop runs every 5 minutes. Fingerprints
are `<metric>:<bucket epoch>`.

Settings: `GATEKEEPER_ANOMALY_SCORE_THRESHOLD` (4.0),
`GATEKEEPER_ANOMALY_CRITICAL_SCORE` (10.0), `GATEKEEPER_ANOMALY_DROP_FRACTION`
(0.1). Floors and windows: `baseline_constants.py`.

### Blind spots

- Cold start: nothing is claimed for a metric until it has 24 hours of
  history, and the hour-of-week baseline needs 3 weeks. The Phase 1/2 fixed
  thresholds cover this period. From 24 hours to 3 days the baseline ignores
  the daily cycle (`recent_hours`), so busy-hour peaks score higher; the
  floors absorb most of that.
- Poisoning: an attack that ramps slowly, or repeats at the same hour for
  3+ weeks, becomes the baseline. Medians resist a few bad hours, not weeks.
- No backfill: hours missed while the worker or Redis was down are not
  recorded. HTTP counters live 3 hours, so if the pipeline was broken a 0 may
  be recorded for an hour that had traffic; the drop rule then cannot tell an
  outage from a broken metrics pipeline (its message says so).
- Hourly granularity: a burst inside one hour is diluted across it; fast
  bursts are a job for the fixed-threshold rules.
- Spikes only above baseline (plus the http_total drop); a drop in signups
  or gateway traffic is not flagged.
- Holidays and launches look like anomalies; expect a few warnings.
