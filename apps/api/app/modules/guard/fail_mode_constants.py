"""Defaults for how Guard behaves when it cannot decide (#2686).

One place for the fail-closed defaults so the database model, the policy
sync payload, the config API and Lens report the same thing.
"""
from __future__ import annotations

# CLI hook behaviour when the Guard API is unreachable or the local policy
# cannot be trusted. Matches GuardConfig.fail_mode's column default.
DEFAULT_FAIL_MODE = "fail_closed"
# Server-side behaviour when the policy engine errors. Matches
# GuardConfig.deny_on_error's column default.
DEFAULT_DENY_ON_ERROR = True

# Gateway response check that could not run (engine or parsing error) in a
# workspace that denies on error.
RESPONSE_GATE_ERROR_STATUS = 502
RESPONSE_GATE_ERROR_TYPE = "conduct_guard_response_unverified"
RESPONSE_GATE_ERROR_MESSAGE = (
    "ConductGuard could not check this response, and this workspace blocks "
    "responses when a policy check fails. Retry, or turn off 'Deny on error' "
    "in Guard settings to let unchecked responses through."
)
# record_fail_open surface label for an allowed, unchecked response.
FAIL_OPEN_SURFACE_RESPONSE = "proxy_response"
