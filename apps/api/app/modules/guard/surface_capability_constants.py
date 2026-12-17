"""Vocabulary for per-surface capability declarations (#2686).

Each declared field takes one mode from its vocabulary below, plus a short
evidence note. The generator renders these into the coverage document; the
tests reject any mode outside the vocabulary.
"""
from __future__ import annotations

# Pre-call, response, streaming and observation.
ENFORCED = "enforced"          # stops the action or reply before it takes effect
CONDITIONAL = "conditional"    # enforced only when the named condition holds
NEXT_CALL = "next_call"        # recorded now; a block hit denies the next call
ADVISORY = "advisory"          # records or warns; never prevents
OBSERVED = "observed"          # records the event; no policy evaluation
NOT_SUPPORTED = "not_supported"

# Approval.
WAITS = "waits"                    # blocks for a bounded time waiting for a decision
DENY_UNTIL_APPROVED = "deny_until_approved"  # denies now; the retry after approval proceeds
PAUSES_RUN = "pauses_run"          # halts a workflow run until a decision
TREATED_AS_DENY = "treated_as_deny"  # approval verdict is a plain deny

# Error and offline behaviour.
FAIL_CLOSED = "fail_closed"            # always denies
FOLLOWS_FAIL_MODE = "follows_fail_mode"  # workspace fail_mode (default fail_closed)
FOLLOWS_DENY_ON_ERROR = "follows_deny_on_error"  # workspace deny_on_error (default on)
FAIL_OPEN = "fail_open"                # allows

# Workspace advisory_mode.
HONORED = "honored"
IGNORED = "ignored"
NOT_APPLICABLE = "n/a"

CAPABILITY_MODES: dict[str, frozenset[str]] = {
    "pre_call": frozenset({ENFORCED, CONDITIONAL, ADVISORY, NOT_SUPPORTED}),
    "response": frozenset({ENFORCED, CONDITIONAL, NEXT_CALL, ADVISORY, NOT_SUPPORTED}),
    "streaming": frozenset({ENFORCED, CONDITIONAL, ADVISORY, NOT_SUPPORTED}),
    "approval": frozenset({WAITS, DENY_UNTIL_APPROVED, PAUSES_RUN, TREATED_AS_DENY, NOT_SUPPORTED}),
    "observation": frozenset({OBSERVED, ADVISORY, NOT_SUPPORTED}),
    "on_error": frozenset({FAIL_CLOSED, FOLLOWS_FAIL_MODE, FOLLOWS_DENY_ON_ERROR, FAIL_OPEN}),
    "offline": frozenset({FAIL_CLOSED, FOLLOWS_FAIL_MODE, FOLLOWS_DENY_ON_ERROR, FAIL_OPEN, NOT_APPLICABLE}),
    "advisory_mode": frozenset({HONORED, IGNORED, NOT_APPLICABLE}),
}
CAPABILITY_FIELDS: tuple[str, ...] = tuple(CAPABILITY_MODES)

# Column headings in the generated document.
FIELD_LABELS: dict[str, str] = {
    "pre_call": "Pre-call",
    "response": "Response",
    "streaming": "Streaming",
    "approval": "Approval",
    "observation": "Observation",
    "on_error": "Engine error",
    "offline": "Guard unreachable",
    "advisory_mode": "Advisory mode",
}

# Client acceptance on a real install, per surface.
# ``partial``: some protocols or gates of the surface are accepted, the rest are not;
# the acceptance evidence says which. Any state but pending requires that evidence.
ACCEPTANCE_PENDING = "pending"
ACCEPTANCE_PARTIAL = "partial"
ACCEPTANCE_VERIFIED = "verified"
ACCEPTANCE_STATES = frozenset({ACCEPTANCE_PENDING, ACCEPTANCE_PARTIAL, ACCEPTANCE_VERIFIED})
