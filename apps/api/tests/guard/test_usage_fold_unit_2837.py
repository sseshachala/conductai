"""#2837 unit tests for the usage fold helpers (no database)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.modules.guard.audit_chain import compute_v3
from app.modules.guard.audit_export import EXPORT_FIELDS, serialize_event, serialize_usage
from app.modules.guard.models import GuardAuditEvent, GuardEventUsage
from app.modules.guard.routers.events_common import _event_to_dict
from app.modules.guard.usage_fold import (
    FOLDED_EVENTS_SQL, USAGE_FIELDS, compute_usage_hash, fold_value,
)

EVENT_ID = uuid.uuid4()
USAGE = {"tokens_before": 10, "tokens_after": 20, "tokens_saved": 0, "cost_usd_before": 0.5,
         "cost_usd_after": 0.5, "duration_ms": 7, "execution_status": "success",
         "result_summary": "ok", "blast_radius": {"a": 1}, "usage_source": "client_reported",
         "usage_status": "complete"}


def test_usage_fields_are_all_hashed_columns_of_the_event():
    from app.modules.guard.audit_chain import HASHED_FIELDS_V3
    assert set(USAGE_FIELDS) <= set(HASHED_FIELDS_V3)  # i.e. none of them may be rewritten after sealing


def test_usage_hash_binds_usage_to_the_sealed_event():
    base = compute_usage_hash(EVENT_ID, "h" * 64, USAGE)
    assert base == compute_usage_hash(EVENT_ID, "h" * 64, dict(USAGE))
    assert base != compute_usage_hash(EVENT_ID, "x" * 64, USAGE)
    assert base != compute_usage_hash(uuid.uuid4(), "h" * 64, USAGE)
    assert base != compute_usage_hash(EVENT_ID, "h" * 64, {**USAGE, "cost_usd_after": 0.6})
    assert len(base) == 64


def test_fold_value_prefers_attached_usage_and_falls_back_to_the_column():
    event = GuardAuditEvent(id=EVENT_ID, ai_tool="claude_code", decision="allowed", duration_ms=3)
    assert fold_value(event, "tokens_before") is None
    event._usage = SimpleNamespace(**{**USAGE, "duration_ms": None})
    assert fold_value(event, "tokens_before") == 10 and fold_value(event, "blast_radius") == {"a": 1}
    assert fold_value(event, "duration_ms") == 3  # usage has no value: the column stands
    assert fold_value(event, "decision") == "allowed"  # non-usage columns are never overlaid


def test_fold_value_ignores_mocks_without_attached_usage():
    assert fold_value(MagicMock(tokens_before=4), "tokens_before") == 4


def test_event_to_dict_reports_folded_usage():
    event = GuardAuditEvent(
        id=EVENT_ID, workspace_id=uuid.uuid4(), ai_tool="claude_code", decision="allowed", source="hook",
        ts=datetime.now(timezone.utc), tool_call="Bash")
    assert _event_to_dict(event)["tokens_before"] is None
    event._usage = SimpleNamespace(**USAGE)
    out = _event_to_dict(event)
    assert (out["tokens_before"], out["cost_usd_after"], out["execution_status"]) == (10, 0.5, "success")
    assert out["usage_status"] == "complete" and out["blast_radius"] == {"a": 1}


def test_export_keeps_sealed_columns_and_carries_usage_separately():
    event = GuardAuditEvent(id=EVENT_ID, workspace_id=uuid.uuid4(), ai_tool="claude_code", decision="allowed",
                            ts=datetime.now(timezone.utc), hash_version=3, previous_hash="", entry_hash="e" * 64)
    row = GuardEventUsage(event_id=EVENT_ID, event_entry_hash="e" * 64, recorded_at=datetime.now(timezone.utc),
                          usage_hash="u" * 64, **USAGE)
    rec = serialize_event(event, 1, row)
    assert list(rec) == list(EXPORT_FIELDS)
    assert rec["tokens_before"] is None and rec["cost_usd_after"] is None  # sealed values, hash still matches
    assert rec["usage"]["tokens_before"] == 10 and rec["usage"]["usage_hash"] == "u" * 64
    assert serialize_usage(None) is None and serialize_event(event, 1)["usage"] is None
    assert compute_v3(rec) == compute_v3({**rec, "usage": None})  # the appended usage is outside the hash


def test_folded_sql_overlays_only_usage_columns_one_row_per_event():
    assert "LEFT JOIN guard_event_usage u ON u.event_id = e.id" in FOLDED_EVENTS_SQL
    for name in USAGE_FIELDS:
        assert f"COALESCE(u.{name}, e.{name}) AS {name}" in FOLDED_EVENTS_SQL
    assert "COALESCE(u.decision" not in FOLDED_EVENTS_SQL and "e.entry_hash" in FOLDED_EVENTS_SQL


def test_folded_event_queries_select_only_from_the_folded_subquery():
    """Guards the adapt_on_names wiring: a stray base-table reference would silently cross-join."""
    from sqlalchemy import func, select
    from sqlalchemy.dialects import postgresql

    from app.modules.guard.usage_fold import FoldedEvent, folded_budget_eligible

    query = (select(func.sum(FoldedEvent.cost_usd_after), FoldedEvent.ai_tool, FoldedEvent.user_email)
             .where(FoldedEvent.workspace_id == uuid.uuid4(), FoldedEvent.ts >= datetime.now(timezone.utc),
                    folded_budget_eligible(), FoldedEvent.cost_usd_after.isnot(None))
             .group_by(FoldedEvent.ai_tool, FoldedEvent.user_email))
    sql = str(query.compile(dialect=postgresql.dialect()))
    outer = sql[sql.index(") AS guard_audit_events_folded"):]
    assert sql.count("FROM guard_audit_events") == 1  # only inside the subquery
    assert "guard_audit_events_folded.workspace_id" in outer and "guard_audit_events.workspace_id" not in outer
    assert "LEFT OUTER JOIN guard_event_usage ON guard_event_usage.event_id = guard_audit_events.id" in sql


def test_usage_hash_covers_workspace_time_and_previous_link():
    from app.modules.guard.usage_fold import usage_record_hash

    ws, at = uuid.uuid4(), datetime(2026, 12, 17, 1, 2, 3, 456789, tzinfo=timezone.utc)
    kw = dict(workspace_id=ws, recorded_at=at, previous_usage_hash=None)
    base = compute_usage_hash(EVENT_ID, "h" * 64, USAGE, **kw)
    assert base != compute_usage_hash(EVENT_ID, "h" * 64, USAGE, **{**kw, "previous_usage_hash": "p" * 64})
    assert base != compute_usage_hash(EVENT_ID, "h" * 64, USAGE, **{**kw, "workspace_id": uuid.uuid4()})
    assert base != compute_usage_hash(EVENT_ID, "h" * 64, USAGE, **{**kw, "recorded_at": at + timedelta(microseconds=1)})
    row = GuardEventUsage(workspace_id=ws, event_id=EVENT_ID, event_entry_hash="h" * 64, recorded_at=at,
                          previous_usage_hash=None, usage_hash=base, **USAGE)
    assert usage_record_hash(row) == base
    row.cost_usd_after = 9.9
    assert usage_record_hash(row) != base
