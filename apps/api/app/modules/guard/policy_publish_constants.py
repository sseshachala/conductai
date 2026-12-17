"""Constants for reviewed Guard policy publishing (#2687 slice 3)."""
from __future__ import annotations

import re

PUBLISH_PERMISSION = "guard.policies.publish"

# Workspace modes. ``direct``: no published version yet, edits apply at once.
# ``reviewed``: only the latest published version is enforced.
MODE_DIRECT = "direct"
MODE_REVIEWED = "reviewed"

SOURCE_PUBLISH = "publish"
SOURCE_ROLLBACK = "rollback"

# Domain separation for the snapshot content hash.
CONTENT_HASH_DOMAIN = "conduct.guard.policy.snapshot.v1"

# Personas compared in diffs and warmed after publish. ``proxy`` is the legacy
# name of ``gateway`` and the persona the gateway evaluates; custom gateway
# rules are stored under it, so the gateway diff column includes its rules.
DIFF_PERSONAS = ("agent", "gateway")
GATEWAY_EVAL_PERSONA = "proxy"
WARM_PERSONAS = ("agent", "proxy", "gateway")

# Rule fields compared in a diff. Values appear only in the live draft diff;
# stored version summaries and audit rows keep field names only.
DIFF_FIELDS = (
    "action", "match_tool", "match_ai_tool", "match_pattern", "match_path_pattern",
    "message", "severity", "except_paths", "inject_guidance", "gates", "risk_tier",
)
DIFF_VALUE_MAX = 300

NOTE_MAX = 1000
VERSIONS_PAGE_MAX = 100
SYNC_CLIENTS_MAX = 500

# Sync-state client kinds.
CLIENT_KIND_HOOK = "hook"

# Conflict codes returned as ``detail.code`` with HTTP 409.
CONFLICT_STALE_BASE = "stale_base_version"
CONFLICT_DRAFT_CHANGED = "draft_changed"
CONFLICT_NO_CHANGES = "no_changes"
CONFLICT_CONCURRENT = "concurrent_publish"
CONFLICT_NO_VERSION = "no_published_version"

# Audit events (guard_audit_events.tool_call).
AUDIT_PUBLISHED = "policy_version_published"
AUDIT_ROLLED_BACK = "policy_version_rolled_back"
AUDIT_DRAFT_DISCARDED = "policy_draft_discarded"
AUDIT_RULE_ID = "policy-version"

# Machine credentials may never publish: an agent must not approve its own
# policy change. These prefixes identify workspace/agent tokens.
MACHINE_TOKEN_PREFIXES = ("cond_agt_", "cond_api_")


# Auto-provisioned agent identities are named "<sign-in user id> (auto)".
AUTO_IDENTITY_LABEL = re.compile(r"^(user_[A-Za-z0-9]+) \(auto\)$")
# Sign-in provider lookups per policies-page load (results are cached per process).
OWNER_PROVIDER_LOOKUPS_MAX = 20
