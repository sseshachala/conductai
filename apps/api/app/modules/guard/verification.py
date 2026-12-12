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
