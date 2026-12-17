"""Configured, observed and verified protection per installation (#2696).

Three separate states for one tool installation, never merged into one
"protected" flag:

- configured: the latest CLI scan reported Conduct-managed entries (self-reported).
- observed:   the event ingest path recorded installation-linked hook activity.
- verified:   ``conduct guard tool verify`` sent a harmless allow and a canary
              block through the installed hook and the API recorded both,
              correlated to this installation, at a stated time.

Verification is synthetic: the canary rows are audit-chain events with a
reserved session id and are excluded from metrics by
``verification.synthetic_event_clause``.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import structlog

from app.modules.guard.models import GuardAuditEvent
from app.modules.guard.verification import (
    CANARY_RULE_ID,
    MAX_PROTECTION_CANARY_ROWS,
    ROUTING_META_KEY,
    VERIFIED_FRESH_DAYS,
    VERIFIED_LOOKBACK_DAYS,
    synthetic_event_clause,
)

log = structlog.get_logger("app.modules.guard.installation_protection")

PROOF_VERIFIED = (
    "At {at}, the installed pre-tool hook allowed a harmless read and blocked a "
    "synthetic canary under rule {rule}; the API recorded both for this installation "
    "under policy hash {policy_hash}. This shows the hook enforced the synced policy on "
    "this installation at that time, not that every tool call, MCP call or model "
    "request is governed."
)
PROOF_CONFIGURED = (
    "The latest scan from this device reported Conduct-managed entries. Configuration "
    "alone does not show that the tool runs them or that any policy is enforced."
)
PROOF_OBSERVED = (
    "The API recorded installation-linked hook activity (not a verification canary). "
    "It shows the hook ran, not that it blocks anything."
)
CANARY_TOOLS = {"claude-code", "codex", "copilot-cli", "cursor", "windsurf"}


def _iso(value):
    return value.isoformat() if value else None


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _installation_of(event):
    meta = (event.routing_meta or {}).get(ROUTING_META_KEY) or {}
    value = meta.get("installation_id")
    return value if isinstance(value, str) else None


def _identity(event):
    if event.agent_identity_id:
        return {"kind": "agent_identity", "agent_identity_id": str(event.agent_identity_id)}
    return {"kind": "user" if event.clerk_user_id else "unknown"}


def latest_verifications(db, workspace_id, installation_ids, now=None):
    """Latest allow+block canary pair per installation within the lookback.

    Returns ``{installation_id: record}``. Workspace-scoped; only events whose
    stored verification installation id matches are counted, so a canary from
    another installation or workspace can never verify this one.
    """
    wanted = {i for i in installation_ids if i}
    if not wanted:
        return {}
    now = now or datetime.now(timezone.utc)
    ws = uuid.UUID(str(workspace_id))
    since = now - timedelta(days=VERIFIED_LOOKBACK_DAYS)
    rows = (
        db.query(GuardAuditEvent)
        .filter(
            GuardAuditEvent.workspace_id == ws,
            GuardAuditEvent.ts >= since,
            synthetic_event_clause(GuardAuditEvent),
            GuardAuditEvent.decision.in_(("allowed", "blocked")),
        )
        .order_by(GuardAuditEvent.ts.desc())
        .limit(MAX_PROTECTION_CANARY_ROWS)
        .all()
    )
    sessions: dict[tuple[str, str], dict] = {}
    for event in rows:
        install = _installation_of(event)
        if install not in wanted:
            continue
        pair = sessions.setdefault((install, event.hook_session_id), {})
        if event.decision == "blocked" and event.rule_id != CANARY_RULE_ID:
            continue
        pair.setdefault(event.decision, event)  # newest first
    result: dict[str, dict] = {}
    for (install, session), pair in sessions.items():
        allowed, blocked = pair.get("allowed"), pair.get("blocked")
        if not (allowed and blocked):
            continue
        at = max(_aware(allowed.ts), _aware(blocked.ts))
        current = result.get(install)
        if current and current["_at"] >= at:
            continue
        result[install] = {
            "_at": at, "session": session, "verified_at": _iso(at),
            "rule_id": blocked.rule_id, "policy_hash": blocked.policy_hash,
            "allow_event_id": str(allowed.id), "block_event_id": str(blocked.id),
            "allow_tool_use_id": allowed.tool_use_id, "block_tool_use_id": blocked.tool_use_id,
            "identity": _identity(blocked),
        }
    log.info("guard.protection.verifications_read", workspace_id=str(ws),
             installations=len(wanted), canary_rows=len(rows), verified=len(result))
    return result


def _verify_command(framework):
    return f"conduct guard tool verify --tool {framework}"


def protection_view(agent, verification=None, now=None):
    """Build the three-state view from an ``agent_view`` dict and a verification record."""
    now = now or datetime.now(timezone.utc)
    framework = agent.get("framework")
    evidence = agent.get("evidence") or {}
    fresh = agent.get("freshness") == "fresh"
    surfaces = {name: bool(fresh and evidence.get(f"{name}_configured")) for name in ("hooks", "mcp", "gateway")}
    if agent.get("freshness") == "unverified":
        configured_state = "unknown"
    elif evidence.get("config_unreadable"):
        configured_state = "unreadable"
    elif not fresh:
        configured_state = "stale"
    elif surfaces["hooks"]:
        configured_state = "configured"
    elif surfaces["mcp"] or surfaces["gateway"]:
        configured_state = "partial"
    else:
        configured_state = "not_configured"
    observed_state = "observed" if agent.get("hooks_status") == "observed" else (
        "stale" if agent.get("hook_observed_at") else "not_observed")
    verified = {"state": "not_verified", "synthetic": True, "proves": None,
                "next_command": _verify_command(framework) if framework in CANARY_TOOLS else None}
    if framework not in CANARY_TOOLS:
        verified.update(state="unsupported", reason="This client has no supported pre-tool hook canary yet.")
    elif verification:
        at = verification["_at"]
        stale = now - at > timedelta(days=VERIFIED_FRESH_DAYS)
        verified.update({k: v for k, v in verification.items() if not k.startswith("_")})
        verified["state"] = "stale" if stale else "verified"
        verified["proves"] = PROOF_VERIFIED.format(
            at=verification["verified_at"], rule=verification["rule_id"],
            policy_hash=verification.get("policy_hash") or "unknown")
        if not stale:
            verified["next_command"] = None
    return {
        "configured": {"state": configured_state, **surfaces, "source": "cli_scan",
                       "reported_at": _iso(agent.get("last_seen_at")) if isinstance(agent.get("last_seen_at"), datetime)
                       else agent.get("last_seen_at"), "proves": PROOF_CONFIGURED},
        "observed": {"state": observed_state,
                     "last_observed_at": _iso(agent.get("hook_observed_at")) if isinstance(agent.get("hook_observed_at"), datetime)
                     else agent.get("hook_observed_at"),
                     "event_id": agent.get("hook_event_id"), "proves": PROOF_OBSERVED},
        "verified": verified,
    }


def with_protection(db, workspace_id, agents, now=None):
    """Attach ``protection`` to each agent dict (one batched audit query)."""
    now = now or datetime.now(timezone.utc)
    records = latest_verifications(db, workspace_id, [a.get("installation_id") for a in agents], now)
    for agent in agents:
        agent["protection"] = protection_view(agent, records.get(agent.get("installation_id")), now)
    return agents


def verified_count(agents):
    return sum((a.get("protection") or {}).get("verified", {}).get("state") == "verified" for a in agents)


__all__ = ["latest_verifications", "protection_view", "verified_count", "with_protection"]
