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
