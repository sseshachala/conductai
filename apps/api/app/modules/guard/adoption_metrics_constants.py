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

SYNTHETIC_SQL = (
    "(COALESCE(e.hook_session_id ~ :verify_pattern, false)"
    " OR COALESCE(e.routing_meta ? 'verification', false)"
    " OR e.ai_tool = ANY(:synthetic_tools)"
    " OR e.decision = ANY(:synthetic_decisions))"
)
SYNTHETIC_PARAMS = {
    "verify_pattern": VERIFY_SESSION_PATTERN,
    "synthetic_tools": list(SYNTHETIC_AI_TOOLS),
    "synthetic_decisions": list(SYNTHETIC_DECISIONS),
}
# One agent = one (actor, surface) pair. Per-event installation ids are not
# persisted on ordinary hook events, so the installation dimension is a
# documented gap rather than a guess.
ACTOR_SQL = "COALESCE(e.agent_identity_id, e.clerk_user_id)"

# Decision overhead (#2682): time spent evaluating policy, recorded by the hook (client-measured)
# and the gateway (server-measured pre-dispatch policy phase) in routing_meta[DECISION_MS_KEY].
# Kept apart from duration_ms, which is the tool's or model's own run time.
DECISION_MS_KEY = "decision_ms"
DECISION_MS_MAX = 600_000
DECISION_MS_SQL = (
    "(CASE WHEN jsonb_typeof(e.routing_meta -> 'decision_ms') = 'number'"
    " THEN (e.routing_meta ->> 'decision_ms')::numeric END)"
)
