# Plan entitlements (E01-S03, #2680)

Code: `apps/api/app/modules/entitlements/` (`constants.py`, `matrix.py`, `service.py`, `router.py`).
No schema change: the plan is still `workspaces.plan` (`free`, `free_trial`).

## Three kinds of capability (kept separate)

| Class | Meaning | Today |
| --- | --- | --- |
| `free_forever` | Never expires, never funded by Conduct | `guard.policy_enforcement`, `guard.audit_trail`, `guard.audit_export` on every plan |
| `trial_credit` | Funded by Conduct, time and spend bound | `trial.funded_upstream` (plan `free_trial` only) |
| `provider_usage` | Customer's own provider key and bill | `provider.byo_key` (no Conduct cap; spend is recorded by Guard budgets) |

## Matrix v1 (`MATRIX_VERSION = "1"`)

Every value below already existed in code (`trial_seed.py`, `trial_upstream.py`). A change needs a new
version entry; published versions are not edited. `None`/absent means "not capped by plan".

| Limit | `free` | `free_trial` |
| --- | --- | --- |
| `trial.days` | none | 14 |
| `trial.rpm` / `trial.tpm` | none | 60 / 100,000 |
| `trial.monthly_usd` / `trial.hard_usd` | none | 2.0 / 2.0 |
| `trial.daily_requests` (per `trial.cap_window_hours`) | none | 200 (24h) |

Unknown plan ids (for example `pro`, which appears only in a comment today) resolve to `free`: never trial
credit, never fewer protections.

## Service

- `has_feature(plan, feature)`, `limit_for(plan, limit)`, `check_usage(plan, limit, used)`, `transition_effects(from, to)`.
- `GET /entitlements/current` returns the caller workspace's plan, features, limits and `matrix_version`.
  Permission `platform.workflows.view`; it only ever reads the workspace resolved from the caller's auth.

## Enforcement points

1. `trial_upstream.resolve_trial_key`: the platform-funded key requires the `trial.funded_upstream` entitlement
   (replaces a direct `plan == free_trial` compare); the daily cap uses `check_usage` on `trial.daily_requests`.
   Behaviour is unchanged. The Redis reservation keeps its existing fail-open on Redis outage, bounded by the
   DB count and the `$2` hard budget.
2. `trial_seed` and `trial_upstream` constants (`TRIAL_DAYS`, `TRIAL_RPM`, `TRIAL_DAILY_CAP`, ...) are derived
   from the matrix, so there is one source of values.

## Quota behaviour

Over the trial daily cap, `resolve_trial_key` returns `exceeded` and no platform key is issued; policy
enforcement and audit continue. Provider usage is never capped by plan.

## Retention

Plan does not change retention. Audit retention is deployment-configured (`docs/reference/audit-retention.md`,
`GUARD_AUDIT_RETENTION_DAYS`, unset = no cleanup); search embeddings default to 30 days.

## Upgrade and downgrade

- Trial to free (`trial_teardown.teardown_trial`, on real provider key connect or expiry sweep): drops only the
  trial-credit capability, trial identity and the workspace-default trial rate-limit and spend-budget rows.
  `transition_effects` raises if a transition would remove a protected feature, so teardown is a no-op on that
  failure. Audit events, chain, checkpoints and archives are never touched by a plan change.
- Free to trial happens only on fresh `free` workspaces (`seed_trial`); a paid or active workspace is never
  overwritten.
- A real paid plan does not exist in code; its matrix entry is an owner decision.

## Owner decisions (not decided here)

1. Trial length: **decided 2026-12-12: 14 days everywhere** (backend, CLI installer, product copy and public pages). Existing trials keep their original expiry.
2. Whether a durable free plan has any numeric caps (requests, members, retained days). None exist today, so `free` has none.
3. Paid plan ids, prices, limits and the funded-credit amount after the trial (currently `$2`, 200 requests/day, 14 days).
4. Whether teardown should keep the workspace-default rate-limit and budget rows instead of deleting them
   (current behaviour, preserved).
5. Which features become optional on downgrade, and a retention window per plan.
6. Whether trial-funded upstream stays Anthropic/OpenAI-key-gated per deployment.

## Reconciliation

| Item | State |
| --- | --- |
| Free plan string, trial seed/teardown/sweep, daily cap, budgets | Existing |
| Versioned matrix, entitlement service, read endpoint, two enforcement points, transition guard | Added here |
| Per-workspace overrides table, plan version on workspace, usage metering for non-trial limits, UI, billing/webhook-driven plan changes, quota concurrency load test | Remaining |
