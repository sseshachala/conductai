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
## Phase 2: authentication and access (`auth.*`)

Modules: `rules/auth_http.py` (Redis counters), `rules/auth_db.py` (database),
`denials.py` (permission-denial counter). Defaults in `phase2_constants.py`;
settings override the starred ones (`GATEKEEPER_AUTH_*`).

| Rule | Signal | Default | Severity |
|---|---|---|---|
| `auth.failed_auth_burst` | 401+403 across the API; and per METHOD + route template | 60/5 min*, 150/15 min*; 30/15 min per route* | warning; critical at 5x |
| `auth.webhook_signature_failures` | POST `/webhooks/*` answered 400/401/403 | 5/15 min* per route | warning; critical at 50 |
| `auth.trial_probe` | 4xx (not 429) on `/guard/trial/*`, `/guard/join*`, and `/guard/*` (unsafe segment such as a NUL byte) | 20/15 min* | warning; critical at 5x |
| `auth.permission_denials` | `check_permission` 403s by permission name or reason | 40/15 min* total, 20 per permission | warning; critical at 5x |
| `auth.probe_limiter_trips` | active `probe_burst:blocked:*` keys (hashed client keys, count) and blocks without an alert marker | any | warning, one summary per hour |
| `auth.new_admin` | `member.role_changed`/`member.added` to admin in `audit_log`, plus non-owner admin rows in `workspace_users` (invite accept, Clerk webhook) in the last 15 min | any | warning; critical if the grantor is not a verified existing admin or the workspace is under 24h old |
| `auth.new_credentials` | agent identities + member tokens per workspace in the last hour | 10* per workspace; more than 3 in a workspace under 1h old | warning (critical at 5x); one info summary for brand-new workspaces |
| `auth.external_invites` | invites to domains other than the owner's (owner email from `users`, else the owner's audit email) in 24h | 3* per workspace | warning |

Notes:
- Permission denials were not logged or counted before. `check_permission`
  now calls `denials.record_denial` before each 403: one HINCRBY into
  `gatekeeper:denied:<epoch_minute>` with the permission name or a fixed reason
  (`invalid_workspace`, `token_workspace`, `okta_workspace`, `not_member`).
  No user, workspace, token, IP or path. After a Redis error, writes pause for
  60s; allowed requests never touch Redis.
- Webhook 2xx volume is not alerted: the HTTP counters keep per-route fields
  for 4xx/5xx only, so "2xx far above normal" has no safe baseline yet.
- `auth.new_admin` treats a grant with no recorded grantor (for example a Clerk
  `org:admin` membership webhook) as critical by design: that is the path a
  forged webhook would take.
## Phase 1 rules: signup integrity, usage abuse, errors

Thresholds live in `apps/api/app/modules/gatekeeper/phase1_constants.py`; the
ones an operator would tune are `GATEKEEPER_*` settings (listed below).

| Rule | Fires when (default) | Severity |
|---|---|---|
| `signup.spike` | new workspaces in 1h >= 10, or >= 5 in 10 min | warning; critical at 25/h |
| `signup.domain_repeat` | one email domain on >= 4 signups in 1h (big providers and our domains excluded) | warning; critical at 10 |
| `signup.disposable_domain` | a workspace created from a disposable/blocked domain; blocked trial attempts in 1h | created: warning (critical at 4); blocked: info, critical at 10/h |
| `signup.name_repeat` | same workspace name (case-insensitive, default "Engineering" ignored) on >= 4 workspaces in 1h | warning; critical at 10 |
| `signup.unused_new_workspaces` | workspaces 1-7 days old with no `guard_audit_events` | info (count only) |
| `usage.hourly_spike` | a workspace or agent identity: >= 2000 gateway requests or >= $20 in 1h, or >= 10x its previous-day hourly average (min 200 requests) | warning; critical at 5x the absolute thresholds |
| `usage.new_workspace_heavy` | workspace < 24h old with >= 500 gateway requests or >= $5 | warning |
| `usage.trial_limit_hits` | `free_trial` workspace with >= 20 rate/quota/budget refusals in 1h | warning; critical at 200 |
| `errors.server_errors` | 5xx in 15 min >= 10 | warning; critical at 50/15 min or 25/5 min |
| `errors.route_5xx` | one `METHOD template` with >= 5 5xx in 15 min | warning; critical at 25 |
| `errors.validation_surge` | 422 in 15 min >= 100 (input fuzzing) | warning; critical at 500 |
| `errors.not_found_scan` | >= 200 404s across >= 20 distinct route templates in 15 min | warning |

Settings: `GATEKEEPER_SIGNUP_SPIKE_WARN`, `GATEKEEPER_SIGNUP_SPIKE_CRITICAL`,
`GATEKEEPER_SIGNUP_BURST_MIN`, `GATEKEEPER_SIGNUP_DOMAIN_REPEAT`,
`GATEKEEPER_SIGNUP_NAME_REPEAT`, `GATEKEEPER_SIGNUP_BLOCKED_CRITICAL`,
`GATEKEEPER_USAGE_REQUESTS_PER_HOUR`, `GATEKEEPER_USAGE_SPEND_PER_HOUR_USD`,
`GATEKEEPER_USAGE_NEW_WORKSPACE_REQUESTS`, `GATEKEEPER_USAGE_TRIAL_LIMIT_HITS`,
`GATEKEEPER_ERRORS_5XX_WARN`, `GATEKEEPER_ERRORS_5XX_CRITICAL`,
`GATEKEEPER_ERRORS_422_SURGE`.

Data sources:

- Signup emails are not stored queryably (`users` is not filled by onboarding,
  `workspaces` has no email). `signup_notify.send_queued_signups` (after the
  signup commit, both web and CLI trial) and the trial blocked-domain branches
  record the email **domain only** in Redis hashes
  `gatekeeper:signup:{created|blocked}:<10-minute bucket>` (TTL 3h). No
  addresses, no IPs. Writes fail open.
- Usage reads `guard_audit_events` rows with `source='gateway'` (not
  RLS-forced) through per-workspace LATERAL subqueries so the
  `(workspace_id, source, ts)` / `(workspace_id, rule_id, ts)` indexes apply.
- Errors read the per-minute HTTP counters (`s:` and `p:` fields).

Not implemented: an MX-record check (`no_mx`). dnspython is only a transitive
dependency, not declared in `requirements.txt`, so the rule is skipped.

## signup.no_mx: domains that cannot receive email

`rules/signup_mx.py` looks up each email domain seen in new signups during
the last hour (big providers excluded, at most 20 lookups per pass, 2 s
each). A domain with no MX record and no A/AAAA record (no implicit MX,
RFC 5321 §5.1) cannot receive the verification email, so a signup from it
means the flow was bypassed or automated: warning, critical at 3 signups.
DNS timeouts or resolver errors count as unknown and never alert. Verdicts
are cached in Redis (`gatekeeper:mx:<domain>`) for 24h. This proves only
that the domain can receive mail, not that a particular mailbox exists or
belongs to a real person; the emailed link plus the Turnstile check cover
that.
