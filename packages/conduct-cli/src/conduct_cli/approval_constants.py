"""Guard approval wait contract on the client side (#2687).

Mirrors ``apps/api/app/modules/guard/approval_constants.py``. A surface may
block waiting for a human decision only when its installed hook timeout is
longer than the wait; every other surface denies immediately with an explicit
"approval pending - approve in Conduct and retry" message.
"""
from __future__ import annotations

# Hook timeout (seconds) written into Claude Code and Codex PreToolUse entries.
# Without it Claude Code kills the hook at its default timeout and treats the
# kill as a non-blocking error, which would let the tool run (fail open).
APPROVAL_HOOK_TIMEOUT_SEC = 300

# Longest local wait per surface; the server's ``client_wait_sec`` can only
# shorten it. Leaves headroom under APPROVAL_HOOK_TIMEOUT_SEC for the create
# call, the last poll and process start-up.
CLIENT_MAX_WAIT_SEC = {
    "claude-code": 240,
    "codex": 240,
}

SURFACE_ALIASES = {
    "claude-code-hook": "claude-code",
    "codex-cli": "codex",
    "codex-desktop": "codex",
}

CREATE_TIMEOUT_SEC = 8
POLL_TIMEOUT_SEC = 5
POLL_INTERVAL_SEC = 3.0

# Outcomes returned by conduct_cli.hooks.approval_client.request_approval.
APPROVED = "approved"        # consumed a bound approval for this exact call
PENDING = "pending"          # no decision (yet); deny now, retry after approval
DENIED = "denied"            # rejected, revoked, expired, used or mismatched
UNAVAILABLE = "unavailable"  # Guard API unreachable or not configured

RETRY_HINT = "Approve it in Conduct, then retry the same action."

# `conduct guard approvals` (#2687 slice 2). Lifecycle labels the API returns
# in ``state``; ``expired`` is sent to the API as status ``timed_out``.
LIST_STATUSES = ("pending", "approved", "used", "rejected", "revoked", "expired", "timed_out", "all")
LIST_STATUS_TO_API = {"expired": "timed_out"}
DEFAULT_REVOKE_REASON = "Revoked from the Conduct CLI"
REVOKE_REASON_MAX_CHARS = 2000
APPROVER_PERMISSION = "platform.approvals.decide"
APPROVALS_HTTP_TIMEOUT_SEC = 20
