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

# A response-gate rule asked for approval. A reply cannot wait for a human
# and a retry produces a different reply, so the reply is withheld (#2686).
RESPONSE_APPROVAL_WITHHELD_MESSAGE = (
    "This reply matched a ConductGuard rule that requires approval. Replies "
    "cannot wait for approval, so it was withheld."
)
# Prefix for rule hits allowed because the workspace runs in advisory mode.
ADVISORY_MESSAGE_PREFIX = "[advisory] "

# Workflow brain/agentic tool call whose Guard check could not run (#2686).
RUNTIME_TOOL_CHECK_ERROR_MESSAGE = (
    "ConductGuard could not check this tool call, and this workspace blocks "
    "tool calls when a policy check fails."
)
