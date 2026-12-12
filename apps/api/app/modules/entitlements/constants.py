"""Identifiers for the plan entitlement matrix (E01-S03, #2680).

Only values that already exist in the code base live here. Anything marked
OWNER DECISION in docs/architecture/plan-entitlements.md is deliberately absent.
"""
from __future__ import annotations

# Bump when any plan's features/limits change; old versions stay readable so
# evidence can cite the matrix that was in force.
MATRIX_VERSION = "1"

# Plan identifiers as stored in workspaces.plan.
PLAN_FREE = "free"
PLAN_FREE_TRIAL = "free_trial"

# Capability classes (kept separate on purpose).
CLASS_FREE_FOREVER = "free_forever"      # never expires, never funded by Conduct
CLASS_TRIAL_CREDIT = "trial_credit"      # Conduct-funded, time/spend bound
CLASS_PROVIDER_USAGE = "provider_usage"  # customer's own provider key and bill
CAPABILITY_CLASSES = frozenset({CLASS_FREE_FOREVER, CLASS_TRIAL_CREDIT, CLASS_PROVIDER_USAGE})

# Features.
FEATURE_POLICY_ENFORCEMENT = "guard.policy_enforcement"
FEATURE_AUDIT_TRAIL = "guard.audit_trail"
FEATURE_AUDIT_EXPORT = "guard.audit_export"
FEATURE_BYO_PROVIDER_KEY = "provider.byo_key"
FEATURE_TRIAL_FUNDED_UPSTREAM = "trial.funded_upstream"

# Limits (None in a plan means "not capped by plan").
LIMIT_TRIAL_DAYS = "trial.days"
LIMIT_TRIAL_RPM = "trial.rpm"
LIMIT_TRIAL_TPM = "trial.tpm"
LIMIT_TRIAL_MONTHLY_USD = "trial.monthly_usd"
LIMIT_TRIAL_HARD_USD = "trial.hard_usd"
LIMIT_TRIAL_DAILY_REQUESTS = "trial.daily_requests"
LIMIT_TRIAL_CAP_WINDOW_HOURS = "trial.cap_window_hours"

# Features no plan transition may ever remove: enforcement and evidence.
PROTECTED_FEATURES = frozenset(
    {FEATURE_POLICY_ENFORCEMENT, FEATURE_AUDIT_TRAIL, FEATURE_AUDIT_EXPORT}
)

# Plans whose id is not in the matrix resolve to this plan (least-surprise:
# never fewer protections than free, never funded trial credit).
FALLBACK_PLAN = PLAN_FREE
