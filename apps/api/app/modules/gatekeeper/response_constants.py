"""Constants for gatekeeper response: containment, escalation and trial egress rules."""
from __future__ import annotations

# ── Containment ────────────────────────────────────────────────────────────
REDIS_TRIAL_PAUSE_KEY = "gatekeeper:contain:trial_paused"
REDIS_BLOCKED_DOMAINS_KEY = "gatekeeper:contain:blocked_domains"
REDIS_ACTION_PREFIX = "gatekeeper:contain:action"   # NX marker so each action is announced once
STATE_CACHE_SECONDS = 10.0                          # trial path reads Redis at most this often

# Critical findings from these rules pause the anonymous trial.
PAUSE_ON_CRITICAL: frozenset[str] = frozenset({
    "signup.spike", "signup.domain_repeat", "signup.disposable_domain",
    "auth.trial_probe", "trial.egress_config", "trial.custom_upstream_refused",
})
# Warning-or-worse findings from these rules add their domain(s) to the trial blocklist.
BLOCK_DOMAIN_RULES: frozenset[str] = frozenset({
    "signup.domain_repeat", "signup.disposable_domain", "signup.no_mx",
})
DOMAIN_MAX_CHARS = 253

ACTION_PAUSE = "trials_paused"
ACTION_BLOCK = "domain_blocked"
CONTAIN_EVENT = "gatekeeper.containment"
CONTAIN_FAILED_EVENT = "gatekeeper.containment_failed"

UNDO_RESUME = "python -m app.modules.gatekeeper.containment resume"
UNDO_UNBLOCK = "python -m app.modules.gatekeeper.containment unblock {domain}"

# ── Escalation ─────────────────────────────────────────────────────────────
REDIS_THREAD_KEY = "gatekeeper:incident:thread"     # Slack ts of the open incident's parent message
REDIS_EMAIL_LAST_KEY = "gatekeeper:incident:email_last"
CRITICAL_PREFIX = ":red_circle: CRITICAL"
EMAIL_SUBJECT_PREFIX = "[Conduct gatekeeper]"
EMAIL_MAX_FINDINGS = 25
EMAIL_SENT_EVENT = "gatekeeper.email_sent"
EMAIL_FAILED_EVENT = "gatekeeper.email_failed"
EMAIL_SKIPPED_EVENT = "gatekeeper.email_rate_limited"

# ── Trial egress rules ─────────────────────────────────────────────────────
TRIAL_PLAN = "free_trial"
EGRESS_SERVICES_CRITICAL: frozenset[str] = frozenset({"proxy_config"})
EGRESS_SERVICES_WARNING: frozenset[str] = frozenset({"webhook"})
CUSTOM_UPSTREAM_RULE_ID = "trial-custom-upstream"   # rule_id the gateway records on refusal
CUSTOM_UPSTREAM_WINDOW_MINUTES = 60
MANY_IPS_WINDOW_MINUTES = 60
MANY_IPS_YOUNG_DAYS = 7
MANY_IPS_DEFAULT = 20
ROW_LIMIT = 200
