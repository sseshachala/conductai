"""Shared narrow read of guard events for the adoption metrics (#2682).

Built with SQLAlchemy Core (no string-built SQL). Production event rows are wide (large JSONB), so
every section reads this one projection: columns the covering index carries, plus a precomputed
``synthetic`` flag and a sampling ``bucket``. ``routing_meta`` is never read here; verification
rows that only carry the routing_meta marker are found through a small partial index.
"""
from __future__ import annotations

import sqlalchemy as sa

from app.modules.guard.adoption_metrics_constants import (
    DECISION_MS_KEY, SAMPLE_BUCKETS, SYNTHETIC_AI_TOOLS, SYNTHETIC_DECISIONS, VERIFICATION_MARKER_KEY,
)
from app.modules.guard.models import GuardAuditEvent, GuardEventUsage
from app.modules.guard.verification import VERIFY_SESSION_PATTERN, VERIFY_SESSION_PREFIX

EV = GuardAuditEvent.__table__
USAGE = GuardEventUsage.__table__

# Light table handles for small side tables (read-only, fixed shape).
MEMBERS = sa.table("guard_member_config", sa.column("workspace_id"), sa.column("clerk_user_id"),
                   sa.column("active"))
WORKSPACES = sa.table("workspaces", sa.column("id"), sa.column("created_at"))
INBOX = sa.table("guard_inbox", sa.column("workspace_id"), sa.column("status"),
                 sa.column("resolved_reason"), sa.column("first_seen_at"))
CONFIG = sa.table("guard_config", sa.column("workspace_id"), sa.column("fail_mode"))


def scan_cte(workspace_id, since, until, from_ts=None) -> sa.CTE:
    """Materialized projection of the workspace's events in [``from_ts`` or all history, ``until``).

    Materialized so the synthetic flag is computed once per row, not once per aggregate.
    """
    marked = (sa.select(EV.c.id).where(EV.c.workspace_id == workspace_id,
                                       EV.c.routing_meta.has_key(VERIFICATION_MARKER_KEY))
              .subquery("marked"))
    synthetic = sa.or_(
        # Cheap prefix test first so the regex only runs on canary-shaped sessions (same semantics).
        sa.func.coalesce(sa.and_(EV.c.hook_session_id.startswith(VERIFY_SESSION_PREFIX, autoescape=True),
                                 EV.c.hook_session_id.op("~")(VERIFY_SESSION_PATTERN)), sa.false()),
        EV.c.ai_tool.in_(SYNTHETIC_AI_TOOLS),
        EV.c.decision.in_(SYNTHETIC_DECISIONS),
        marked.c.id.is_not(None),
    )
    query = (
        sa.select(
            EV.c.id, EV.c.ts,
            sa.cast(sa.func.coalesce(EV.c.agent_identity_id, EV.c.clerk_user_id), sa.Text).label("actor"),
            EV.c.clerk_user_id, EV.c.ai_tool, EV.c.source, EV.c.decision, EV.c.rule_id, EV.c.lifecycle_state,
            sa.func.coalesce(USAGE.c.execution_status, EV.c.execution_status).label("execution_status"),
            sa.func.coalesce(USAGE.c.duration_ms, EV.c.duration_ms).label("duration_ms"),
            synthetic.label("synthetic"),
            (sa.func.abs(sa.func.hashtext(sa.cast(EV.c.id, sa.Text))) % SAMPLE_BUCKETS).label("bucket"),
        )
        .select_from(EV.outerjoin(USAGE, sa.and_(USAGE.c.event_id == EV.c.id, EV.c.ts >= since, USAGE.c.recorded_at >= since))
                     .outerjoin(marked, marked.c.id == EV.c.id))
        .where(EV.c.workspace_id == workspace_id, EV.c.ts < until)
    )
    if from_ts is not None:
        query = query.where(EV.c.ts >= from_ts)
    return query.cte("scan").prefix_with("MATERIALIZED")


def decision_ms_expr():
    """routing_meta.decision_ms as a number, or NULL when absent or not numeric."""
    meta = EV.c.routing_meta
    return sa.case((sa.func.jsonb_typeof(meta[DECISION_MS_KEY]) == "number",
                    sa.cast(meta[DECISION_MS_KEY].astext, sa.Numeric)))
