# ConductGuard — Spend Controls

ConductGuard enforces AI spend limits at two levels: workspace (the whole team) and per-developer. Limits are checked on every tool call before it executes.

---

## Budget Types

| Budget type | Scope | Enforced by |
|---|---|---|
| **Workspace hard cap** | All developers in the workspace combined | `hard_limit_usd` on the workspace budget row |
| **Per-developer cap** | Individual developer's monthly spend | `monthly_limit_usd` on a developer-scoped budget row (`clerk_user_id` set) |
| **Alert threshold** | Notify Slack when spend reaches N% of limit | `alert_threshold_pct` (default 80%) |

---

## How Enforcement Works

On every PreToolUse hook call, the CLI sends a request to:

```
POST /guard/spend/budget-check
{
  "workspace_id": "...",
  "clerk_user_id": "user_...",
  "monthly_cost_usd": 42.15
}
```

The API checks:

1. **Workspace hard cap** — if current month's total spend across all developers ≥ `hard_limit_usd`, returns `hard_blocked: true`
2. **Per-developer cap** — if this developer's spend ≥ their `monthly_limit_usd`, returns `hard_blocked: true`
3. **Alert threshold** — if spend crossed a new 5% increment above `alert_threshold_pct`, sends a Slack alert (deduped — fires once per 5% band, not on every call)

When `hard_blocked: true`, the hook exits with code 2 and shows the message inline in Claude Code:

```
# Workspace block:
Your team's monthly AI budget of $50.00 has been reached.
New tool calls are paused until the limit is raised.
Contact your security team.

# Per-developer block:
You've reached your monthly AI spend limit of $25.00.
New tool calls are paused. Contact your manager to have your limit raised.
```

---

## Setting Budgets (Admin Only)

Go to **Guard → Spend** in the ConductGuard dashboard.

### Workspace budget

| Field | Description |
|---|---|
| Monthly limit | Alert fires when spend crosses `alert_threshold_pct` of this |
| Hard cap | All tool calls blocked when this is reached |
| Alert threshold | % of monthly limit that triggers a Slack notification (default 80%) |

### Per-developer budget

Set a `Default per developer` limit to apply the same cap to all developers. Override individual developers by selecting them from the member list.

Budget inputs accept values as low as $0.01 — useful for testing enforcement on small amounts.

---

## Slack Alerts

When spend crosses an alert threshold, a Slack message is posted to the configured alert channel:

```
🟡 ConductGuard Spend Alert
Team spend has reached 85% of the monthly budget ($50.00).
Current spend: $42.75
Remaining: $7.25
```

Alerts are deduped per 5% increment — if the threshold is 80%, alerts fire at 80%, 85%, 90%, 95%, and 100%. Not on every individual tool call.

Configure the alert channel at **Guard → Settings → Alert channel**.

---

## Cost Tracking

Spend is tracked per session and per audit event. The dashboard shows:

- **Today's cost** — Claude vs Codex breakdown sub-line
- **Cost trend chart** — daily / weekly / monthly stacked bar chart (Claude, Codex, other)
- **Per-developer breakdown** — who is spending what this month

Cost data comes from the `total_cost_usd` field on `guard_sessions` and `cost_usd_after` on `guard_audit_events`, populated by the PostToolUse hook from Claude Code's token usage data.

Hook usage is append-only (#2837): the PostToolUse report is stored in `guard_event_usage`, not written onto the sealed `guard_audit_events` row, so hook events have a NULL `cost_usd_after` on the row itself. Spend summaries, budget checks, the budget reconciler and the dashboard cost fallback read cost through `FoldedEvent` / `FOLDED_EVENTS_SQL` (`apps/api/app/modules/guard/usage_fold.py`), which joins each event to its single usage row, so totals are the same as before and nothing is counted twice. New spend queries over `guard_audit_events` must use the folded form. See `docs/reference/data-protection-and-audit-evidence.md`.

---

## Database Schema

```sql
-- guard_spend_budgets
id                      UUID  primary key
workspace_id            UUID  FK → workspaces
clerk_user_id           TEXT  NULL = workspace-level; set = per-developer
monthly_limit_usd       FLOAT not null
hard_limit_usd          FLOAT nullable
per_run_limit_usd       FLOAT nullable  -- cap per run id (#2689)
alert_threshold_pct     INT   default 80
default_per_developer_usd FLOAT nullable
last_alert_pct_bucket   INT   nullable  -- dedup: last 5%-band that fired an alert
```

---

## Reconciliation with Actual API Bills

ConductGuard spend tracking is based on token counts reported by Claude Code's hook system — it is not reconciled against Anthropic or OpenAI invoices. Use it for relative tracking and enforcement. For billing reconciliation, compare against your Anthropic Console usage report.

> Tracked in: [GitHub Issue — billing reconciliation](https://github.com/sseshachala/conductai/issues)

## Gateway budgets, run caps and rate limits (#2689)

### Reservation and settlement

With `BUDGET_LEDGER_ENABLED=true`, the gateway reserves the estimated cost of
every request against each applicable hard-capped budget before it dispatches.
The check and the increment run in one Redis Lua script, so concurrent
requests cannot overspend. Settlement then replaces the estimate with the
actual cost:

| Outcome | Settlement |
|---|---|
| Request never reached the provider | Reservation released |
| Completed, or cancelled mid-stream, with a known cost | Committed at the actual cost; the unused estimate is freed |
| Reached the provider but the cost is unknown (partial or failed stream) | Reservation stays open and keeps counting; it is never refunded. The reconciler settles it from the audit row |
| Settled twice (retry, duplicate callback) | The second call changes nothing; a retry never charges twice |

A client retry is a new request with its own reservation. A gateway fallback to
another upstream inside one request shares the single reservation.

`BUDGET_LEDGER_ENABLED=false` (the default) turns off pre-flight enforcement.
Spend is then tracked and alerted on after the fact only. Cost sources stay
separate: provider usage cost is what budgets enforce; subscription billing and
retrospective estimates are reported, never added to enforced totals; a call
whose cost cannot be computed is shown as unknown, not as zero.

### Per-run caps

A budget can carry `per_run_limit_usd` (set it on `PUT` of the budget, alongside
`hard_limit_usd`). A request that carries a run id reserves
against that run's own counter in the same all-or-nothing step as the monthly
budgets. When the cap would be exceeded the gateway returns 402 with
`refusing_budget.scope = "run"`, audit rule `guard.budget_run_cap_exceeded`, and
releases any monthly reservation it had already taken. Requests that carry no run id are
not subject to a run cap. Run counters live only in Redis and expire after seven
days; a Redis flush during a run restarts that run's tally. The cap is a
runaway-loop guard. Monthly, agent and identity caps still bound a caller that
rotates run ids.

### Rate limits

Profile and agent requests-per-minute and tokens-per-minute are admitted by an
atomic Redis script and settled to actual token usage. An over-limit request
gets 429 with `Retry-After` and the caller's own provider error shape:

```json
// Anthropic-compatible routes
{"type":"error","error":{"type":"rate_limit_error","message":"Requests-per-minute limit of 5 reached. (Conduct rule: rate-limit)"}}
// OpenAI-compatible routes (Chat Completions, Responses)
{"error":{"message":"...","type":"requests","param":null,"code":"rate_limit_exceeded"}}
```

`type` is `requests` or `tokens` on OpenAI routes. The `X-Conduct-Rule` response
header repeats the rule id. Other operations keep the Conduct error body.

### Redis outage

Every enforcement path fails closed:

| Control | When Redis (or the ledger) is unreachable |
|---|---|
| Profile / agent rate limits | 503 `Rate-limit service unavailable`, with `Retry-After`; provider-shaped as above |
| Monthly and run budgets (ledger enabled) | 503; no request dispatches without confirmed capacity; run refusals release earlier reservations |
| Settlement | A failed commit keeps the reservation; capacity is never refunded on error |

Not an outage: with the ledger flag off nothing is enforced pre-flight. Check
`BUDGET_LEDGER_ENABLED` (and `BUDGET_LEDGER_ALLOWLIST`) when verifying a
workspace.

### Alerts

Alerts never gate requests. `alert_threshold_pct` triggers a Slack and log
alert once per 5 percent bucket of workspace-wide month-to-date cost. Blocking
comes only from the hard caps above. Known limitation: the alert compares the
workspace total with each budget's limit, not that budget's own scope.

### Test coverage

`apps/api/tests/guard/test_budget_validation_matrix_2689.py` (concurrency, cancel,
retry, partial failure, outage, alerts) and
`test_gateway_provider_error_shapes_2689.py` run on in-process Redis.
`test_gateway_profile_rate_limits_postgres.py` runs against the CI Redis and
Postgres services.
