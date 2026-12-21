"""Thresholds and keys for gatekeeper Phase 1 rules (signup, usage, errors).

Defaults suit current scale (tens of signups a day, a handful of active
workspaces). Values marked "setting" can be overridden by the named
``app.core.config`` setting; rules read them through ``phase1_settings.cfg``.
"""
from __future__ import annotations

# ── Signup integrity ────────────────────────────────────────────────────────
SIGNUP_WINDOW_MINUTES = 60
SIGNUP_SPIKE_WARN = 10                 # setting gatekeeper_signup_spike_warn
SIGNUP_SPIKE_CRITICAL = 25             # setting gatekeeper_signup_spike_critical
SIGNUP_BURST_WINDOW_MINUTES = 10
SIGNUP_BURST_MIN = 5                   # setting gatekeeper_signup_burst_min
SIGNUP_DOMAIN_REPEAT_MIN = 4           # setting gatekeeper_signup_domain_repeat
SIGNUP_DOMAIN_REPEAT_CRITICAL = 10
SIGNUP_NAME_REPEAT_MIN = 4             # setting gatekeeper_signup_name_repeat
SIGNUP_NAME_REPEAT_CRITICAL = 10
SIGNUP_BLOCKED_ATTEMPTS_CRITICAL = 10  # setting gatekeeper_signup_blocked_critical
UNUSED_WORKSPACE_MIN_AGE_HOURS = 24
UNUSED_WORKSPACE_MAX_AGE_DAYS = 7

# Big shared providers and our own domains never count as a repeated domain.
DOMAIN_REPEAT_ALLOWLIST: frozenset[str] = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
    "yahoo.com", "icloud.com", "me.com", "proton.me", "protonmail.com",
    "conductai.ai", "b2bsphere.com",
})
# Default names the onboarding path assigns; repeats of these are expected.
NAME_REPEAT_IGNORE: frozenset[str] = frozenset({"engineering", ""})
NAME_MAX_CHARS = 40

# Domain-only signup counters (written by gatekeeper.signup_counters).
# Hash gatekeeper:signup:<kind>:<epoch_bucket> field <domain> -> count.
SIGNUP_COUNTER_PREFIX = "gatekeeper:signup"
SIGNUP_KIND_CREATED = "created"        # workspace provisioned (web or CLI trial)
SIGNUP_KIND_BLOCKED = "blocked"        # trial attempt refused for a blocked domain
SIGNUP_BUCKET_SECONDS = 600
SIGNUP_COUNTER_TTL_SECONDS = 3 * 3600
DOMAIN_MAX_CHARS = 120

# ── Usage abuse (guard_audit_events, source='gateway') ──────────────────────
USAGE_WINDOW_MINUTES = 60
USAGE_BASELINE_HOURS = 24              # previous-day window before the last hour
USAGE_REQUESTS_PER_HOUR = 2000         # setting gatekeeper_usage_requests_per_hour
USAGE_REQUESTS_CRITICAL_FACTOR = 5     # critical at 5x the absolute threshold
USAGE_SPEND_PER_HOUR_USD = 20.0        # setting gatekeeper_usage_spend_per_hour_usd
USAGE_BASELINE_FACTOR = 10.0           # N x own previous-day hourly average
USAGE_BASELINE_MIN_REQUESTS = 200      # ignore relative jumps below this volume
NEW_WORKSPACE_AGE_HOURS = 24
NEW_WORKSPACE_REQUESTS = 500           # setting gatekeeper_usage_new_workspace_requests
NEW_WORKSPACE_SPEND_USD = 5.0
TRIAL_PLAN = "free_trial"
TRIAL_LIMIT_RULE_IDS: tuple[str, ...] = (
    "rate-limit", "trial-quota", "trial-expired",
    "guard.budget_cap_exceeded", "guard.budget_run_cap_exceeded",
)
TRIAL_LIMIT_HITS_WARN = 20             # setting gatekeeper_usage_trial_limit_hits
TRIAL_LIMIT_HITS_CRITICAL = 200
USAGE_MAX_FINDINGS = 20                # per rule per run

# ── Errors / fuzzing (ctx.http_counts) ──────────────────────────────────────
ERRORS_WINDOW_MINUTES = 15
ERRORS_SHORT_WINDOW_MINUTES = 5
ERRORS_5XX_WARN = 10                   # setting gatekeeper_errors_5xx_warn (15 min)
ERRORS_5XX_CRITICAL = 50               # setting gatekeeper_errors_5xx_critical (15 min)
ERRORS_5XX_CRITICAL_5MIN = 25
ERRORS_ROUTE_5XX_MIN = 5
ERRORS_ROUTE_5XX_CRITICAL = 25
ERRORS_422_SURGE = 100                 # setting gatekeeper_errors_422_surge (15 min)
ERRORS_422_CRITICAL_FACTOR = 5
ERRORS_404_SURGE = 200                 # total 404s in 15 min
ERRORS_404_DISTINCT_TEMPLATES = 20     # across this many distinct route templates
ERRORS_MAX_ROUTES = 10
