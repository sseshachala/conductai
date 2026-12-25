"""Trial-only platform upstream fallback (epic #1567 PR 2).

When a workspace on `plan='free_trial'` sends a proxy request authenticated by
its trial `AgentIdentity` and has no vault key, this module returns the
platform-funded key from `GUARD_TRIAL_ANTHROPIC_KEY` (Render env). Any other
empty-vault case stays fail-closed at proxy.py.

The trial branch is fenced by:
- workspace.plan == 'free_trial'
- provider == 'anthropic'  (only provider funded today; add later if needed)
- agent_identity is the trial identity (name matches, unexpired, active)
- vault is empty (caller already checked; enforced by call-site position)
- request-count cap: at most `TRIAL_DAILY_CAP` proxy requests per workspace
  per 24h, counted from `guard_audit_events` (cheap; post-response but the
  fence is checked *before* handing out the key)

Returns `(key, status)`:
- `("<env-key>", "active")` — hand this to the caller as `real_key`
- `(None, "expired")`      — trial identity past `expires_at`
- `(None, "exceeded")`     — trial cap already hit for today
- `(None, "ineligible")`   — any gate not met (wrong plan, wrong provider,
                              not the trial identity, env var missing)
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Literal

import structlog
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.entitlements.constants import (
    FEATURE_TRIAL_FUNDED_UPSTREAM, LIMIT_TRIAL_CAP_WINDOW_HOURS, LIMIT_TRIAL_DAILY_REQUESTS,
)
from app.modules.entitlements.service import check_usage, has_feature, limit_for
from app.modules.guard.trial_seed import TRIAL_IDENTITY_NAME, TRIAL_PLAN

log = structlog.get_logger(__name__)

GUARD_TRIAL_ANTHROPIC_KEY_ENV = "GUARD_TRIAL_ANTHROPIC_KEY"
GUARD_TRIAL_OPENAI_KEY_ENV = "GUARD_TRIAL_OPENAI_KEY"
# Provider → env-var name for the platform-funded trial upstream key.
# Adding a provider = one entry here + one Render env var, no code fork.
# Cap semantics are SHARED across providers (see try_reserve_trial_slot):
# a workspace gets TRIAL_DAILY_CAP total requests per day regardless of
# which provider it hits — that matches the existing agent-identity
# scope of the Redis counter.
TRIAL_UPSTREAM_KEY_ENV_BY_PROVIDER = {
    "anthropic": GUARD_TRIAL_ANTHROPIC_KEY_ENV,
    "openai": GUARD_TRIAL_OPENAI_KEY_ENV,
}
# Cap values come from the versioned entitlement matrix (E01-S03, #2680).
TRIAL_DAILY_CAP = int(limit_for(TRIAL_PLAN, LIMIT_TRIAL_DAILY_REQUESTS))
TRIAL_CAP_WINDOW_HOURS = int(limit_for(TRIAL_PLAN, LIMIT_TRIAL_CAP_WINDOW_HOURS))
TrialStatus = Literal["active", "expired", "exceeded", "ineligible"]

# A platform-funded key may only ever travel to the vendor's own API host.
# A workspace-configured upstream (proxy_config LLM_UPSTREAM or a profile
# upstream_url) is attacker-controllable on a trial workspace, and forwarding
# the key there hands it over (incident 2026-12-24).
TRIAL_CUSTOM_UPSTREAM_EVENT = "guard.trial.custom_upstream_refused"
TRIAL_CUSTOM_UPSTREAM_RULE = "trial-custom-upstream"
TRIAL_CUSTOM_UPSTREAM_DETAIL = (
    "trial_custom_upstream: the trial key only works with the provider's own API. "
    "Remove the custom upstream or add your own key in Settings → Environments."
)


def _redis_client():
    """Same shape as `app.modules.guard.rate_limit._redis_client` — lazy
    import so tests can monkeypatch and the module loads without redis."""
    import redis as _redis
    from app.core.config import settings as _settings
    return _redis.from_url(_settings.redis_url, decode_responses=True)


def try_reserve_trial_slot(workspace_id: str, agent_identity_id: str) -> bool:
    """Atomically reserve a slot in today's trial-cap window.

    Uses Redis INCR (single-command atomic) so two concurrent requests
    can't both pass the `< CAP` check. Returns True if the request is
    under cap after the reservation, False if the reservation put us at
    or over cap (caller should return 'exceeded').

    Fails open when Redis is unreachable: logs a warning and returns True.
    Rate-limit convention across the codebase (see `rate_limit.py`) — a
    Redis outage shouldn't defeat trial availability, and the per-workspace
    `guard_spend_budgets.hard_limit_usd = $2` cap bounds abuse anyway.
    """
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    key = f"guard:trial:cap:{workspace_id}:{agent_identity_id}:{day}"
    try:
        r = _redis_client()
        pipe = r.pipeline()
        pipe.incr(key, 1)
        pipe.expire(key, TRIAL_CAP_WINDOW_HOURS * 3600)
        count, _ = pipe.execute()
        return int(count or 0) <= TRIAL_DAILY_CAP
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "guard.trial.reserve_redis_unavailable",
            workspace_id=workspace_id,
            err=str(exc),
        )
        return True


def get_trial_cap_used(db: Session, workspace_id: str, agent_identity_id: str) -> int:
    """Count trial-identity audit rows in the last `TRIAL_CAP_WINDOW_HOURS`.

    Single source of truth for the trial cap counter — the proxy fence in
    `resolve_trial_key` and the read-out in `/guard/trial/session` both call
    this so the window/columns can't drift between call sites.
    """
    now = datetime.now(timezone.utc)
    return db.execute(
        text("""
            SELECT COUNT(*) FROM guard_audit_events
            WHERE workspace_id = :ws
              AND agent_identity_id = :aid
              AND ts >= :cutoff
        """),
        {
            "ws": str(workspace_id),
            "aid": str(agent_identity_id),
            "cutoff": now - timedelta(hours=TRIAL_CAP_WINDOW_HOURS),
        },
    ).scalar() or 0


def resolve_trial_key(
    db: Session,
    workspace_id: str,
    provider: str,
    agent_identity_id: str | None,
) -> tuple[str | None, TrialStatus]:
    """Trial-only platform upstream key resolver. See module docstring."""
    env_var = TRIAL_UPSTREAM_KEY_ENV_BY_PROVIDER.get(provider)
    if env_var is None:
        # Provider outside the trial-funded set (Perplexity, Bedrock, etc.)
        # — user brings their own vendor key via the workspace vault.
        return None, "ineligible"

    env_key = os.environ.get(env_var) or ""
    if not env_key:
        # Trial-funded set includes this provider, but no key is
        # configured on this deploy. Trial workspaces still authenticate
        # to the proxy, but the upstream call has nowhere to go — same
        # outcome as a truly-unsupported provider from the user's POV.
        return None, "ineligible"

    if not agent_identity_id:
        return None, "ineligible"

    row = db.execute(
        text("""
            SELECT ai.expires_at, ai.lifecycle_state, ai.name, w.plan
            FROM agent_identities ai
            JOIN workspaces w ON w.id = ai.workspace_id
            WHERE ai.id = :aid AND ai.workspace_id = :ws
            LIMIT 1
        """),
        {"aid": agent_identity_id, "ws": str(workspace_id)},
    ).fetchone()
    if row is None:
        return None, "ineligible"
    # Server-side entitlement: platform-funded upstream is a trial-credit
    # capability, never implied by free-forever or provider-usage features.
    if not has_feature(row.plan, FEATURE_TRIAL_FUNDED_UPSTREAM):
        return None, "ineligible"
    if row.name != TRIAL_IDENTITY_NAME:
        return None, "ineligible"
    if row.lifecycle_state != "active":
        return None, "ineligible"

    now = datetime.now(timezone.utc)
    if row.expires_at is None or row.expires_at <= now:
        return None, "expired"

    # #1587 A4: race-free cap check via Redis atomic INCR. Falls back to
    # DB count (with the original race) only when Redis is unreachable.
    if not try_reserve_trial_slot(str(workspace_id), agent_identity_id):
        return None, "exceeded"
    # Belt+braces: DB count catches Redis-outage windows AND deliberate
    # Redis resets (e.g. ops flushed the bucket mid-day). `>= CAP` matches
    # the original pre-A4 semantic so a workspace that has already
    # completed CAP requests stays rejected even if the Redis bucket says
    # otherwise. Cheap SUM against indexed columns.
    used = get_trial_cap_used(db, workspace_id, agent_identity_id)
    if not check_usage(row.plan, LIMIT_TRIAL_DAILY_REQUESTS, used + 1).allowed:
        return None, "exceeded"

    # #1587 A3: opportunistic Slack alert on aggregate trial-key spend.
    # Fires from here so the check piggybacks on real trial traffic instead
    # of needing a cron. Rate-limited + threshold-gated inside the alerter;
    # never raises (guarded by trial_spend_alert itself).
    from app.modules.guard.observability.trial_spend_alert import check_and_alert_trial_spend
    check_and_alert_trial_spend(db)

    return env_key, "active"


def trial_upstream_allowed(provider: str, upstream: str | None) -> bool:
    """True only when ``upstream`` is exactly the vendor default for ``provider``
    (https, same host, default port, no path). Anything else is refused so the
    platform-funded trial key never leaves for a caller-chosen host."""
    from urllib.parse import urlsplit

    from app.modules.guard.gateway_helpers import VENDOR_DEFAULTS

    default = VENDOR_DEFAULTS.get(provider)
    if not default or not upstream:
        return False
    try:
        got, want = urlsplit(upstream.strip()), urlsplit(default)
        port = got.port
    except ValueError:
        return False
    return (
        got.scheme == "https"
        and (got.hostname or "").lower() == want.hostname
        and port in (None, 443)
        and not got.username and not got.password
        and got.path.rstrip("/") == ""
        and not got.query and not got.fragment
    )
