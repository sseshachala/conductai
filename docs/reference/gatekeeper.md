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
