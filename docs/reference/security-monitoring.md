# Security monitoring (gatekeeper step 1)

Continuous outside-in checks of the live Conduct site, run by GitHub Actions.
Added after the 2026-12-20 probing incident (public `/openapi.json`, ~520
probed paths, forged unsigned Clerk webhooks) so that a regression of those
fixes, or new exposure, is detected within about 15 minutes.

- Workflow: [`.github/workflows/security-monitor.yml`](../../.github/workflows/security-monitor.yml)
- Code: [`scripts/security_monitor/`](../../scripts/security_monitor/) (stdlib-only Python)
- Tests: `python -m pytest -q -p no:cacheprovider scripts/security_monitor/tests` (mocked HTTP, no network)

## Schedule

| Trigger | What runs |
|---|---|
| `schedule` every 15 minutes (`*/15 * * * *`) | Live-site monitor job |
| `workflow_dispatch` | Live-site monitor job, on demand |
| `pull_request` touching the monitor | Unit tests only; no live requests |

GitHub may delay scheduled runs under load, and disables schedules in a
repository with no activity for 60 days.

## Checks

Probe targets default to `https://api.conductai.ai`, `https://conductai.ai`
and `https://gateway.conductai.ai`. Override with repository variables
`SECMON_API_BASE`, `SECMON_WEB_BASE`, `SECMON_GATEWAY_BASE`.

| Check | Request | Pass when |
|---|---|---|
| API health | `GET /health` | 200 |
| API docs hidden | `GET /docs`, `GET /redoc`, `GET /openapi.json` | 404 each (a redirect fails) |
| Clerk webhook signature | unsigned `POST /webhooks/clerk` `{}` | 400 |
| GitHub webhook signature | unsigned `POST /webhooks/github` `{}` | any 4xx (2xx means accepted) |
| Vercel webhook signature | unsigned `POST /webhooks/vercel` `{}` | any 4xx |
| Anonymous playbook submit | `POST /playbooks/submit` `{"yaml_content":"name: x","recaptcha_token":"fake"}` | 401 or 403 |
| HSTS | `GET` on every public URL in `HSTS_URLS`: conductai.ai, www, app, and `/health` on api and gateway | 2xx/3xx with `Strict-Transport-Security` |
| TLS certificate | TLS handshake to each host | valid chain, more than 14 days to expiry |
| Dependabot | `GET /repos/{repo}/dependabot/alerts?state=open&severity=critical,high` | no open alerts |
| Code scanning | `GET /repos/{repo}/code-scanning/alerts?state=open` | no open alert with severity error, high or critical |
| Secret scanning | `GET /repos/{repo}/secret-scanning/alerts?state=open` | no open alerts |

A GitHub endpoint that answers 401/403/404 (token scope, feature off) is
reported as **unavailable** in the summary, not as a failure. The workflow
token has `security-events: read`; if secret scanning or Dependabot is
unavailable with it, add an optional repository secret
`SECURITY_MONITOR_GITHUB_TOKEN` (fine-grained, read-only: Dependabot alerts,
Code scanning alerts, Secret scanning alerts on this repository) and the
monitor uses it in place of `GITHUB_TOKEN`.

### Staying under the probe-burst limiter

The API limiter (`apps/api/app/middleware/probe_burst.py`) counts
401/403/404/405/410/422 per client and returns 429 after 60 in 300 s.
`/health` is exempt. A run sends at most 7 requests that can land on a counted
status (the code refuses to run a plan of 10 or more), and runs are 15 minutes
apart, so the monitor cannot trip the limiter or fire its Slack alert. GitHub
runners share egress addresses, so other tenants' traffic could in theory
share a window; a 429 on a probe shows up as a failure with that status.

## Alerting and dedupe

- **Slack:** set repository secret **`SECURITY_SLACK_WEBHOOK_URL`** (a Slack
  incoming-webhook URL for the security channel). The monitor posts only on a
  state change: a check that newly fails, a check that recovers, a new GitHub
  finding, or a finding that is resolved. A failure that persists is not
  re-posted.
- **Email:** the job fails (exit 1) whenever any live-site probe fails, when a
  new GitHub finding appears, or when a Slack post for a state change fails.
  GitHub's failed-workflow email for scheduled runs is the email channel and
  works with or without the Slack secret. A persisting probe failure fails
  every run; an already-reported open finding does not.
- **Unset secret:** the run logs a warning, skips Slack and still fails on
  failures.
- **State:** stored in the Actions cache (`actions/cache/restore` and
  `actions/cache/save`). Cache keys are immutable, so each run saves under
  `security-monitor-state-<run_id>-<attempt>` and the next run restores the
  newest entry by the `security-monitor-state-` prefix. The cache was chosen
  over artifacts because restore needs no extra token permission. State holds
  check names, pass/fail words and finding ids with short labels only. If the
  Slack post fails, the previous state is kept so the next run retries. If the
  cache is evicted (unused for 7 days), the next run treats every current
  failure and finding as new and alerts once.
- **Redaction:** messages, logs and the summary pass through
  `scripts/security_monitor/redact.py` (Slack webhook URLs, bearer and GitHub
  or Slack tokens, common API key shapes, URL credentials and secret query
  parameters, plus the run's own token and webhook values) and are truncated.
  Response bodies are drained and never stored; secret-scanning labels use the
  secret type, never the value.

Each run writes a table of every check to the job summary.

## API-side probe-burst Slack alerts

The limiter itself alerts through
`apps/api/app/modules/guard/observability/platform_slack.py`
(`post_platform_alert`), which uses the Slack Bot API, not a webhook. It needs
both environment variables on the API service:

- `SLACK_BOT_TOKEN` (bot token with `chat:write`)
- `CONDUCT_INTERNAL_ALERT_SLACK_CHANNEL` (channel id the bot is a member of)

If either is empty the alert is log-only (`platform.alert_would_fire`). On
Render, also set `PROBE_LIMITER_XFF_HOPS=2` so the limiter keys on the real
client address (see [security baseline](security-baseline.md#probe-burst-limiter)).

## Limits

- Outside-in only: it confirms known fixes stay in place and certificates and
  headers are sound. It does not discover new routes, test authenticated
  paths, or read API logs.
- Detection latency is the schedule interval plus GitHub scheduling delay.
- Public hosts are listed in `constants.py` (`HSTS_URLS`, `EXTRA_TLS_HOSTS`); TLS expiry also covers www, app, staging and clerk. staging is behind Vercel SSO, so it gets a certificate check only. flight, docs and schemas.conductai.ai do not resolve today; add them when they go live.
- Only HSTS is checked; CSP and other headers are not.
- Code-scanning severity uses `security_severity_level` when present, else the
  rule severity.
- Run the probe manually with `workflow_dispatch` after changing targets.
