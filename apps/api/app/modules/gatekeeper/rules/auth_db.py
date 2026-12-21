"""Phase 2 auth rules over the database: new admins, credential bursts and
invites to outside email domains.

Tables read (none has FORCE ROW LEVEL SECURITY): workspaces, workspace_users,
audit_log, agent_identities, guard_member_config, workspace_invites, users.
Findings carry workspace ids, counts, domains and hashed member ids only.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.core.config import settings
from app.modules.gatekeeper import phase2_constants as C
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.types import Finding, RuleContext


def _h(v: Any) -> str | None:
    return hashlib.sha256(str(v).encode()).hexdigest()[:12] if v else None


def _age_hours(now: datetime, created: datetime | None) -> float | None:
    return None if created is None else round((now - created).total_seconds() / 3600, 1)


_AUDIT_ADMIN_GRANTS = text("""
    SELECT a.workspace_id, a.resource_id AS member, a.actor_id AS actor, a.created_at AS at,
           w.created_at AS ws_created, w.owner_id
    FROM audit_log a JOIN workspaces w ON w.id = a.workspace_id
    WHERE a.created_at >= :since AND a.created_at <= :now
      AND ((a.action = 'member.role_changed' AND a.metadata->>'to_role' = :admin)
        OR (a.action = 'member.added' AND a.metadata->>'role' = :admin))
    ORDER BY a.created_at
    LIMIT :lim
""")

# Admin rows that appear without going through the audited endpoints (invite
# acceptance, Clerk organization webhooks). The owner's own row is excluded.
_NEW_ADMIN_ROWS = text("""
    SELECT wu.workspace_id, wu.clerk_user_id AS member, wu.invited_by AS actor, wu.joined_at AS at,
           w.created_at AS ws_created, w.owner_id
    FROM workspace_users wu JOIN workspaces w ON w.id = wu.workspace_id
    WHERE wu.role = :admin AND wu.joined_at >= :since AND wu.joined_at <= :now
      AND wu.clerk_user_id IS DISTINCT FROM w.owner_id
    ORDER BY wu.joined_at
    LIMIT :lim
""")

_ACTOR_IS_ADMIN = text("""
    SELECT 1 FROM workspace_users
    WHERE workspace_id = :ws AND clerk_user_id = :actor AND role = :admin AND joined_at < :at
    LIMIT 1
""")


def _actor_is_admin(db: Any, row: Any) -> bool:
    if not row.actor:
        return False
    if row.owner_id and row.actor == row.owner_id:
        return True
    return db.execute(_ACTOR_IS_ADMIN, {"ws": row.workspace_id, "actor": row.actor,
                                        "admin": C.ADMIN_ROLE, "at": row.at}).first() is not None


@rule("auth.new_admin", "New workspace admins; critical if the grantor is not an existing admin or the workspace is <24h old")
def new_admin(ctx: RuleContext) -> list[Finding]:
    since = ctx.now - timedelta(minutes=C.DB_LOOKBACK_MINUTES)
    params = {"since": since, "now": ctx.now, "admin": C.ADMIN_ROLE, "lim": C.DB_ROW_LIMIT}
    events: dict[tuple[str, str], tuple[Any, str]] = {}
    for row in ctx.db.execute(_AUDIT_ADMIN_GRANTS, params).fetchall():
        events.setdefault((str(row.workspace_id), str(row.member)), (row, "audit_log"))
    for row in ctx.db.execute(_NEW_ADMIN_ROWS, params).fetchall():
        events.setdefault((str(row.workspace_id), str(row.member)), (row, "workspace_users"))
    findings: list[Finding] = []
    for (ws, member), (row, source) in sorted(events.items()):
        age = _age_hours(ctx.now, row.ws_created)
        young = age is not None and age < C.YOUNG_WORKSPACE_ADMIN_HOURS
        actor_ok = _actor_is_admin(ctx.db, row)
        reasons = ([] if actor_ok else ["grantor is not a verified existing admin"]) + (
            [f"workspace is {age}h old"] if young else [])
        sev = "critical" if reasons else "warning"
        findings.append(Finding(
            "auth.new_admin", sev, f"New admin in workspace {ws}",
            f"Member {_h(member)} became admin (source {source})."
            + (f" Critical: {'; '.join(reasons)}." if reasons else " Granted by an existing admin."),
            f"{ws}:{_h(member)}:{row.at:%Y%m%d}",
            {"workspace_id": ws, "member": _h(member), "actor": _h(row.actor),
             "actor_is_admin": actor_ok, "workspace_age_hours": age, "source": source},
        ))
    return findings


_NEW_CREDENTIALS = text("""
    WITH c AS (
        SELECT workspace_id, 1 AS ai, 0 AS mt FROM agent_identities
        WHERE created_at >= :since AND created_at <= :now
        UNION ALL
        SELECT workspace_id, 0, 1 FROM guard_member_config
        WHERE joined_at >= :since AND joined_at <= :now
    )
    SELECT c.workspace_id, w.created_at AS ws_created,
           SUM(c.ai) AS agent_identities, SUM(c.mt) AS member_tokens
    FROM c JOIN workspaces w ON w.id = c.workspace_id
    GROUP BY c.workspace_id, w.created_at
    ORDER BY c.workspace_id
    LIMIT :lim
""")


@rule("auth.new_credentials", "Bursts of new agent identities / member tokens per workspace, and credentials in brand-new workspaces")
def new_credentials(ctx: RuleContext) -> list[Finding]:
    since = ctx.now - timedelta(minutes=C.CREDENTIALS_LOOKBACK_MINUTES)
    rows = ctx.db.execute(_NEW_CREDENTIALS, {"since": since, "now": ctx.now, "lim": C.DB_ROW_LIMIT}).fetchall()
    threshold = settings.gatekeeper_auth_new_credentials_per_ws
    young_cut = ctx.now - timedelta(minutes=C.YOUNG_WORKSPACE_CREDENTIAL_MINUTES)
    hour = ctx.now.strftime("%Y%m%d%H")
    findings: list[Finding] = []
    young_quiet: list[str] = []
    for r in rows:
        ws, total = str(r.workspace_id), int(r.agent_identities) + int(r.member_tokens)
        young = r.ws_created is not None and r.ws_created >= young_cut
        ev = {"workspace_id": ws, "agent_identities": int(r.agent_identities),
              "member_tokens": int(r.member_tokens), "workspace_age_hours": _age_hours(ctx.now, r.ws_created)}
        if total >= threshold:
            sev = "critical" if total >= threshold * C.CRITICAL_MULTIPLIER else "warning"
            findings.append(Finding(
                "auth.new_credentials", sev, f"Credential burst in workspace {ws}",
                f"{total} credentials created in {C.CREDENTIALS_LOOKBACK_MINUTES} min "
                f"(threshold {threshold}): {ev['agent_identities']} agent identities, "
                f"{ev['member_tokens']} member tokens.",
                f"burst:{ws}:{hour}", {**ev, "threshold": threshold},
            ))
        elif young and total > C.YOUNG_WORKSPACE_CREDENTIALS_WARN:
            findings.append(Finding(
                "auth.new_credentials", "warning", f"Many credentials in new workspace {ws}",
                f"Workspace under {C.YOUNG_WORKSPACE_CREDENTIAL_MINUTES} min old already has {total} new "
                f"credentials (normal signup creates about 2; warn above {C.YOUNG_WORKSPACE_CREDENTIALS_WARN}).",
                f"young:{ws}:{hour}", ev,
            ))
        elif young:
            young_quiet.append(ws)
    if young_quiet:
        findings.append(Finding(
            "auth.new_credentials", "info", "Credentials issued in brand-new workspaces",
            f"{len(young_quiet)} workspace(s) under {C.YOUNG_WORKSPACE_CREDENTIAL_MINUTES} min old received "
            "credentials (expected at signup; logged for correlation with signup rules).",
            f"young-summary:{hour}", {"workspaces": young_quiet[: C.DOMAIN_SAMPLE_MAX], "count": len(young_quiet)},
        ))
    return findings


# Domains are computed in SQL so full addresses never leave the database.
_EXTERNAL_INVITES = text("""
    WITH inv AS (
        SELECT i.workspace_id,
               lower(split_part(i.invited_email, '@', 2)) AS invited_domain,
               lower(split_part(COALESCE(
                   (SELECT u.email FROM users u WHERE u.clerk_id = w.owner_id LIMIT 1),
                   (SELECT a.actor_email FROM audit_log a
                    WHERE a.workspace_id = w.id AND a.actor_id = w.owner_id AND a.actor_email IS NOT NULL
                    ORDER BY a.created_at DESC LIMIT 1)
               ), '@', 2)) AS owner_domain
        FROM workspace_invites i JOIN workspaces w ON w.id = i.workspace_id
        WHERE i.created_at >= :since AND i.created_at <= :now
    )
    SELECT workspace_id, owner_domain, COUNT(*) AS external,
           array_agg(DISTINCT invited_domain) AS domains
    FROM inv
    WHERE owner_domain IS NOT NULL AND owner_domain <> '' AND invited_domain <> owner_domain
    GROUP BY workspace_id, owner_domain
    ORDER BY workspace_id
    LIMIT :lim
""")


@rule("auth.external_invites", "Invites to email domains other than the workspace owner's, per workspace per day")
def external_invites(ctx: RuleContext) -> list[Finding]:
    since = ctx.now - timedelta(hours=C.EXTERNAL_INVITE_LOOKBACK_HOURS)
    rows = ctx.db.execute(_EXTERNAL_INVITES, {"since": since, "now": ctx.now, "lim": C.DB_ROW_LIMIT}).fetchall()
    threshold = settings.gatekeeper_auth_external_invites_per_ws
    findings: list[Finding] = []
    for r in rows:
        n = int(r.external)
        if n < threshold:
            continue
        ws = str(r.workspace_id)
        domains = sorted(d for d in (r.domains or []) if d)[: C.DOMAIN_SAMPLE_MAX]
        findings.append(Finding(
            "auth.external_invites", "warning", f"Invites to outside domains from workspace {ws}",
            f"{n} invites in {C.EXTERNAL_INVITE_LOOKBACK_HOURS}h to domains other than the owner's "
            f"({r.owner_domain}): {', '.join(domains)} (threshold {threshold}).",
            f"{ws}:{ctx.now:%Y%m%d}",
            {"workspace_id": ws, "owner_domain": r.owner_domain, "external_invites": n,
             "domains": domains, "threshold": threshold},
        ))
    return findings
