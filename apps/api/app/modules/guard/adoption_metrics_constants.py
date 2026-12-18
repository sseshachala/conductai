"""Definitions behind the adoption metrics (#2682). Mirrored in docs/reference/adoption-metrics.md."""
from __future__ import annotations

from app.modules.guard.verification import VERIFY_SESSION_PATTERN

METRICS_VERSION = 2
DEFAULT_WEEKS = 8
MAX_WEEKS = 26
RETENTION_DAYS = 7

# A decision counts as enforcement evidence when a policy evaluation produced it.
ENFORCED_DECISIONS = ("allowed", "blocked", "warned", "approval_pending", "approved", "rejected")
ERROR_DECISION = "error"
# Lifecycle states that mean a durable-audit row never completed.
FAILED_LIFECYCLE_STATES = ("orphaned", "expired")
FALSE_POSITIVE_REASON = "false_positive"
OVERRIDE_DECISION = "approved"
# Hook blocked a tool call because Guard was unreachable with no cached policy (fail-closed).
UNAVAILABLE_RULE_ID = "guard-unavailable"

# Synthetic = reserved canary session shape (#2696), a routing_meta "verification"
# marker, or the platform's own verify-battery rows. Mirrors verification.py.
SYNTHETIC_AI_TOOLS = ("guard.verify",)
SYNTHETIC_DECISIONS = ("verify_run",)

# One agent = one (actor, surface) pair, actor = COALESCE(agent_identity_id, clerk_user_id).
# Per-event installation ids are not persisted on ordinary hook events, so the installation
# dimension is a documented gap rather than a guess.

# Decision overhead (#2682): time spent evaluating policy, recorded by the hook (client-measured)
# and the gateway (server-measured pre-dispatch policy phase) in routing_meta[DECISION_MS_KEY].
# Kept apart from duration_ms, which is the tool's or model's own run time.
DECISION_MS_KEY = "decision_ms"
DECISION_MS_MAX = 600_000
VERIFICATION_MARKER_KEY = "verification"

# Decision-overhead percentiles need the wide routing_meta, so they use a deterministic hash sample.
SAMPLE_BUCKETS = 1000
DECISION_SAMPLE_LIMIT = 5_000

ADOPTION_SECTION_LOG_EVENT = "guard.adoption_metrics.section"

# Response cache (#2682): the computation is heavy and the figures move slowly.
CACHE_TTL_SECONDS = 900  # just above the prewarm interval so pages never miss between refreshes
CACHE_KEY_PREFIX = "guard:adoption_metrics"
CACHE_LOG_EVENT = "guard.adoption_metrics.cache"

# Prewarm job (#2682): the worker recomputes the cache for recently active workspaces.
PREWARM_INTERVAL_SECONDS = 600
PREWARM_INITIAL_DELAY_SECONDS = 30
PREWARM_WEEKS = (1, 8)
PREWARM_ACTIVE_DAYS = 7
PREWARM_LOCK_KEY = "guard:adoption_metrics:prewarm:lock"
PREWARM_LOG_EVENT = "guard.adoption_metrics.prewarm"
