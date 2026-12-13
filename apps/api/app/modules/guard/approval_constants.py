"""Constants for the Guard approval binding and wait contract (#2687).

Kept apart from the approval service so the per-surface wait contract can be
reviewed (and mirrored by the CLI's ``approval_constants``) in one place.
"""
from __future__ import annotations

# Domain-separation prefix for the canonical action hash. Bump the version
# when the canonical form changes so old approvals can never match new hashes.
ACTION_HASH_DOMAIN = "conduct.guard.approval.action.v1"

# Statuses. ``approved`` rows become single-use through ``consumed_at``;
# ``rejected``, ``revoked`` and ``timed_out`` are terminal.
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_REVOKED = "revoked"
STATUS_TIMED_OUT = "timed_out"
TERMINAL_DENY_STATUSES = frozenset({STATUS_REJECTED, STATUS_REVOKED})

# Gate outcomes returned to every surface.
GATE_PROCEED = "proceed"   # an approved, bound, unconsumed approval was consumed now
GATE_PENDING = "pending"   # a human has not decided yet; deny now, retry after approval
GATE_DENIED = "denied"     # rejected / revoked / not attributable

# How long each surface's client may block waiting for a decision, in
# seconds. Only surfaces whose installed hook timeout exceeds this wait (the
# CLI writes an explicit 300s timeout for Claude Code and Codex) may wait.
# Every other surface gets 0: it returns an explicit "approval pending -
# approve in Conduct and retry" deny immediately. Unknown surfaces get 0.
SURFACE_CLIENT_WAIT_SEC: dict[str, int] = {
    "claude-code": 240,
    "codex": 240,
}

# Surface label aliases so binding compares one canonical label.
SURFACE_ALIASES: dict[str, str] = {
    "claude-code-hook": "claude-code",
    "claude-code-cli": "claude-code",
    "codex-cli": "codex",
    "codex-desktop": "codex",
    "copilot": "copilot-cli",
}

# How many candidate rows to inspect per lookup. A handful is plenty: rows
# are filtered by workspace, actor, rule and action hash first.
CANDIDATE_LIMIT = 5

RETRY_HINT = "Approve this request in Conduct, then retry the same action."

# Workflow brain/agentic block tool calls (runtime). Distinct from the
# workflow ``guard`` block (surface ``workflow``), whose approvals resume a
# paused run instead of being consumed by a retry.
SURFACE_WORKFLOW_AGENT = "workflow-agent"
# Requester identity for runs without a human trigger (schedule, webhook):
# the approval is bound to the workflow that asked.
WORKFLOW_ACTOR_PREFIX = "workflow:"
# ``runs.triggered_by`` holds a Clerk user id for human-started runs.
CLERK_USER_ID_PREFIX = "user_"

# Prefixes on brain tool results so the model (and the run trace) can tell an
# approval wait apart from a hard block.
RUNTIME_PENDING_PREFIX = "[approval_pending]"
RUNTIME_DENIED_PREFIX = "[approval_denied]"

# Lifecycle labels shown to people (web UI, CLI). ``used`` is an approved row
# whose single use was consumed; ``expired`` is the ``timed_out`` status.
STATE_USED = "used"
STATE_EXPIRED = "expired"
# Characters of a machine-credential fingerprint shown to approvers. The
# stored fingerprint is already a one-way hash; this only shortens it.
ACTOR_FINGERPRINT_DISPLAY_CHARS = 12

# Pre-0.20 CLI hooks (conduct-cli 0.11 - 0.19) sent this exact raw surface on
# ``POST /guard/approvals`` and then polled ``GET /guard/approvals/{id}`` for
# ``status == "approved"``. That flow never consumes an approval, so the
# server refuses it: the request is stored as a terminal ``rejected`` row that
# an old client reads as "approval rejected - tool call blocked". New clients
# send a normalized label (``claude-code``, ``cursor``, ...) and are not affected.
LEGACY_CLIENT_SURFACES = frozenset({"claude_code_hook"})
# Stored surface for refused legacy requests. Refused rows carry no action
# hash, so the gate can never match, reuse or consume them.
LEGACY_SURFACE_LABEL = "legacy-cli"
MIN_APPROVAL_CLIENT_VERSION = "0.20.0"
LEGACY_CLIENT_REASON = (
    f"conduct-cli older than {MIN_APPROVAL_CLIENT_VERSION} cannot use single-use approvals. "
    f"Upgrade conduct-cli to >={MIN_APPROVAL_CLIENT_VERSION} in the interpreter your hook uses, "
    "then run: conduct guard sync"
)
