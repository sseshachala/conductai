"""Phase 2 gatekeeper constants: authentication and access rules (``auth.*``).

Defaults sized for current scale (tens of signups a day, a handful of active
workspaces). Operator-tunable thresholds are mirrored as settings in
app/core/config.py (``GATEKEEPER_AUTH_*``); the rest are fixed here.
"""
from __future__ import annotations

# ── auth.failed_auth_burst (HTTP counters) ───────────────────────────────────
FAILED_AUTH_STATUSES = (401, 403)
FAILED_AUTH_SHORT_MINUTES = 5
FAILED_AUTH_LONG_MINUTES = 15
FAILED_AUTH_5M_THRESHOLD = 60          # 401+403 across the API in 5 min
FAILED_AUTH_15M_THRESHOLD = 150        # 401+403 across the API in 15 min
FAILED_AUTH_ROUTE_15M_THRESHOLD = 30   # 401+403 on one METHOD + route template in 15 min
CRITICAL_MULTIPLIER = 5                # count >= threshold * this -> critical
ROUTE_SAMPLE_MAX = 5

# ── auth.webhook_signature_failures ──────────────────────────────────────────
WEBHOOK_PREFIX = "/webhooks"
WEBHOOK_METHOD = "POST"
WEBHOOK_FAILURE_STATUSES = (400, 401, 403)
WEBHOOK_WINDOW_MINUTES = 15
WEBHOOK_FAILURES_15M_THRESHOLD = 5
WEBHOOK_CRITICAL_15M = 50

# ── auth.trial_probe ─────────────────────────────────────────────────────────
# path_template keeps two literal segments, so /guard/trial/provision is
# "/guard/trial/*". A NUL, uppercase or over-long second segment collapses to
# "/guard/*", which is how path fuzzing of the anonymous routes shows up.
TRIAL_PROBE_PREFIXES = ("/guard/trial", "/guard/join")
TRIAL_PROBE_UNSAFE_TEMPLATE = "/guard/*"
TRIAL_PROBE_EXCLUDED_STATUSES = (429,)  # the probe limiter's own answers
TRIAL_PROBE_WINDOW_MINUTES = 15
TRIAL_PROBE_15M_THRESHOLD = 20

# ── auth.permission_denials (Redis counter written by gatekeeper.denials) ────
REDIS_DENIAL_PREFIX = "gatekeeper:denied"   # gatekeeper:denied:<epoch_minute> hash
DENIAL_COUNTER_TTL_SECONDS = 3 * 3600
DENIAL_FIELD_TOTAL = "total"
DENIAL_FIELD_PERMISSION = "perm:"           # perm:<permission name>
DENIAL_FIELD_REASON = "reason:"             # reason:<not_member|token_workspace|...>
DENIAL_REDIS_TIMEOUT_SECONDS = 0.25
DENIAL_REDIS_BACKOFF_SECONDS = 60.0         # skip writes this long after a Redis error
DENIAL_WINDOW_MINUTES = 15
DENIALS_15M_THRESHOLD = 40                  # all denials in 15 min
DENIALS_PER_PERMISSION_15M_THRESHOLD = 20   # one permission or reason in 15 min

# ── auth.probe_limiter_trips (reads app/middleware/probe_burst.py keys) ──────
PROBE_BLOCKED_PATTERN = "probe_burst:blocked:*"
PROBE_ALERTED_PREFIX = "probe_burst:alerted:"
PROBE_SCAN_MAX_KEYS = 1000
PROBE_KEY_SAMPLE_MAX = 5
PROBE_KEY_SAMPLE_HEX = 8

# ── DB rules: auth.new_admin, auth.new_credentials, auth.external_invites ────
DB_LOOKBACK_MINUTES = 15            # > worker interval (5 min); overlap is deduped by fingerprint
ADMIN_ROLE = "admin"
YOUNG_WORKSPACE_ADMIN_HOURS = 24
CREDENTIALS_LOOKBACK_MINUTES = 60
NEW_CREDENTIALS_PER_WS_THRESHOLD = 10       # agent identities + member tokens per workspace per hour
YOUNG_WORKSPACE_CREDENTIAL_MINUTES = 60
# A new workspace normally gets one trial identity and one member token at
# signup, so "any credential in a <1h workspace" is info (logged) and only
# more than this many is a warning.
YOUNG_WORKSPACE_CREDENTIALS_WARN = 3
EXTERNAL_INVITE_LOOKBACK_HOURS = 24
EXTERNAL_INVITES_PER_WS_THRESHOLD = 3
DOMAIN_SAMPLE_MAX = 5
DB_ROW_LIMIT = 500
