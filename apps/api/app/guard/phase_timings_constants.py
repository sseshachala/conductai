"""routing_meta keys for gateway prompt-gate phase timings (milliseconds)."""

# decision_ms (policy evaluation only) lives in adoption_metrics_constants.DECISION_MS_KEY.
POLICY_LOAD_MS_KEY = "policy_load_ms"      # compute_policy: in-process cache hit or DB rebuild
SESSION_LOOKUP_MS_KEY = "session_lookup_ms"  # "first gateway request of this session?" lookup
REDACTION_MS_KEY = "redaction_ms"          # credential redaction passes over the body
QUEUE_MS_KEY = "queue_ms"                  # wait for a threadpool worker
PREP_MS_KEY = "prep_ms"                    # DB session + RLS + new-content slicing + token estimate
BUDGET_MS_KEY = "budget_ms"                # spend-cap / throughput sources (DB reads)

# Every timing key the gate writes to routing_meta (tests exclude these from exact comparisons).
ROUTING_META_TIMING_KEYS = (
    "decision_ms", POLICY_LOAD_MS_KEY, SESSION_LOOKUP_MS_KEY, REDACTION_MS_KEY,
    QUEUE_MS_KEY, PREP_MS_KEY, BUDGET_MS_KEY,
)

# Sink-only keys, consumed to derive decision_ms.
RULE_ENGINE_MS_KEY = "_rule_engine_ms"
OTHER_SOURCES_MS_KEY = "_other_sources_ms"

# Positive session-seen cache (new_content.session_has_prior_gateway_request).
SESSION_SEEN_TTL_SECONDS = 3600
SESSION_SEEN_MAX = 10_000
