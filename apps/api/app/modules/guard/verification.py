"""Harmless enforcement verification (#2696).

``conduct guard tool verify`` sends one allowed and one blocked canary through
the installed pre-tool hook. Canary events carry a reserved hook session id so
the API can keep them in the audit chain without paging anyone or counting
them as observed tool traffic for the installation.
"""
from __future__ import annotations

import re

# A valid UUID whose first group is fixed. Editors normalise session ids with
# ``str(UUID(value))``, which preserves this lowercase form.
VERIFY_SESSION_PREFIX = "c0de5afe-"
VERIFY_SESSION_PATTERN = (
    r"^c0de5afe-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
INSTALLATION_ID_PATTERN = r"^[a-f0-9]{64}$"
ROUTING_META_KEY = "verification"
MAX_EVIDENCE_EVENTS = 10

_SESSION_RE = re.compile(VERIFY_SESSION_PATTERN)


def is_verification_session(value: object) -> bool:
    """True only for the reserved canary session shape."""
    return isinstance(value, str) and bool(_SESSION_RE.match(value))

# conduct-base rule the blocked canary must match (keep in step with the CLI's
# ``verify_constants.CANARY_RULE_ID`` and skill_packs/conduct-base.json).
CANARY_RULE_ID = "conduct-verify-canary"
# A verified result older than this is shown as stale; older than the lookback
# it is not shown at all (the audit row stays in the chain).
VERIFIED_FRESH_DAYS = 7
VERIFIED_LOOKBACK_DAYS = 30
MAX_PROTECTION_CANARY_ROWS = 2000


def synthetic_event_clause(model):
    """SQL predicate for synthetic verification canary rows.

    Metrics and activity counts (#2682) should exclude rows matching this so
    harmless verification never inflates real block or traffic numbers.
    """
    return model.hook_session_id.like(VERIFY_SESSION_PREFIX + "%")
