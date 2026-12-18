"""#2837: post-seal usage is appended, never written onto a sealed audit row.

PostToolUse usage used to rewrite hashed columns of an already-sealed row, so any row with a newer
row after it failed chain verification. Usage now lands in ``guard_event_usage`` (hash-chained per
workspace) and readers fold it onto the event. Needs the migrated PostgreSQL test database
(CI: ``API - lint + migrate + test``); skips without it.

All SQL here is fixed text with bind parameters (``SQL``), nothing is built from strings.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, text
from sqlalchemy.exc import DBAPIError

from app.core.workspace_context import set_workspace_rls
from tests.test_guard_approval_surfaces_postgres import db_factory  # noqa: F401

SESSION = "usage-2837-session"
IN_TOK, OUT_TOK = 1200, 3400

SQL = {
    "event": text("SELECT * FROM guard_audit_events WHERE id = :id"),
    "usage_rows": text("SELECT * FROM guard_event_usage WHERE workspace_id = :ws ORDER BY recorded_at, id"),
    "legacy_backfill": text(
        "UPDATE guard_audit_events SET tokens_before = :i, tokens_after = :o, cost_usd_before = :c, "
        "cost_usd_after = :c, tokens_saved = 0, duration_ms = :d, execution_status = 'success' WHERE id = :id"),
    "tamper_edit": text("UPDATE guard_event_usage SET tokens_before = :t WHERE id = :id"),
    "tamper_delete": text("DELETE FROM guard_event_usage WHERE id = :id"),
    "del_usage": text("DELETE FROM guard_event_usage WHERE workspace_id = :ws"),
    "del_events": text("DELETE FROM guard_audit_events WHERE workspace_id = :ws"),
    "del_sessions": text("DELETE FROM guard_sessions WHERE workspace_id = :ws"),
    "del_config": text("DELETE FROM guard_config WHERE workspace_id = :ws"),
    "mk_role": text(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'usage_2837_rls_probe') "
        "THEN CREATE ROLE usage_2837_rls_probe NOLOGIN; END IF; END $$"),
    "grant_usage": text("GRANT USAGE ON SCHEMA public TO usage_2837_rls_probe"),
    "grant_table": text("GRANT SELECT, INSERT ON guard_event_usage TO usage_2837_rls_probe"),
    "set_role": text("SET LOCAL ROLE usage_2837_rls_probe"),
    "count_usage": text("SELECT count(*) FROM guard_event_usage WHERE event_id = :id"),
    "insert_usage": text(
        "INSERT INTO guard_event_usage (id, workspace_id, event_id, recorded_at, usage_hash) "
        "VALUES (:id, :ws, :event, now(), :h)"),
}


@pytest.fixture
def env(db_factory, monkeypatch):  # noqa: F811
    from app.core import auth
    from app.main import app
    from app.modules.guard.models import GuardConfig
    from app.modules.guard.routers import events_ingest

    state = {"ws": db_factory.workspace(), "other": db_factory.workspace()}
    with db_factory() as db:
        for ws in (state["ws"], state["other"]):
            db.add(GuardConfig(workspace_id=uuid.UUID(ws), invite_code=uuid.uuid4().hex[:16],
                               slug="u-" + uuid.uuid4().hex[:8]))
        db.commit()
    state["active"] = state["ws"]
    app.dependency_overrides[events_ingest._hook_authenticated_workspace] = lambda: (state["active"], "user_2837")
    app.dependency_overrides[auth.get_workspace_id] = lambda: state["active"]
    app.dependency_overrides[auth.get_user_id] = lambda: "user_2837"
    app.dependency_overrides[auth._bearer] = lambda: None
    state.update(factory=db_factory, client=TestClient(app))
    try:
        yield state
    finally:
        for dep in (events_ingest._hook_authenticated_workspace, auth.get_workspace_id,
                    auth.get_user_id, auth._bearer):
            app.dependency_overrides.pop(dep, None)
        with db_factory() as db:
            for ws in (state["ws"], state["other"]):
                for key in ("del_usage", "del_events", "del_sessions", "del_config"):
                    db.execute(SQL[key], {"ws": ws})
            db.commit()


def _event(env, n: int, ws: str | None = None, tool: str = "Bash") -> str:
    ws = ws or env["ws"]
    env["active"] = ws
    body = {"workspace_id": ws, "ai_tool": "claude_code", "tool_call": tool, "decision": "allowed",
            "input_summary": f"call {n}", "hook_session_id": SESSION, "tool_use_id": f"tu-{n}"}
    r = env["client"].post("/guard/events", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _usage(env, n: int | None, ws: str | None = None, **over):
    ws = ws or env["ws"]
    env["active"] = ws
    body = {"workspace_id": ws, "hook_session_id": SESSION, "tool_name": "Bash",
            "tokens_input": IN_TOK, "tokens_output": OUT_TOK, "ai_tool": "claude_code",
            "duration_ms": 250, "execution_status": "success", "result_summary": "ok",
            "blast_radius": {"files": 1}, **over}
    if n is not None:
        body["tool_use_id"] = f"tu-{n}"
    r = env["client"].post("/guard/events/usage", json=body)
    assert r.status_code == 200, r.text
    return r.json()["updated"]


def _expected_cost() -> float:
    from app.modules.guard.routers.events_ingest import TOOL_PRICING
    p = TOOL_PRICING["claude-code"]
    return IN_TOK / 1e6 * p["input"] + OUT_TOK / 1e6 * p["output"]


def _row(env, event_id: str, ws: str | None = None) -> dict:
    with env["factory"]() as db:
        set_workspace_rls(db, ws or env["ws"])
        return dict(db.execute(SQL["event"], {"id": event_id}).mappings().one())


def _usage_rows(env, ws: str | None = None) -> list[dict]:
    ws = ws or env["ws"]
    with env["factory"]() as db:
        set_workspace_rls(db, ws)
        return [dict(r) for r in db.execute(SQL["usage_rows"], {"ws": ws}).mappings()]


def _verify(env, ws: str | None = None) -> dict:
    from app.modules.guard.audit_retention import verify_audit_history
    ws = ws or env["ws"]
    with env["factory"]() as db:
        set_workspace_rls(db, ws)
        return verify_audit_history(db, ws)


def _verify_usage(env, ws: str | None = None) -> dict:
    from app.modules.guard.audit_usage_verify import verify_usage_chain
    ws = ws or env["ws"]
    with env["factory"]() as db:
        set_workspace_rls(db, ws)
        return verify_usage_chain(db, ws)


def _legacy_backfill(env, event_id: str, ws: str, cost: float) -> None:
    """What the pre-#2837 endpoint did to the row."""
    with env["factory"]() as db:
        set_workspace_rls(db, ws)
        db.execute(SQL["legacy_backfill"], {"i": IN_TOK, "o": OUT_TOK, "c": cost, "d": 250, "id": event_id})
        db.commit()


# 1. chain verification ------------------------------------------------------------------------

def test_usage_for_non_tail_row_keeps_chain_valid_and_row_untouched(env):
    first, _second, _third = (_event(env, n) for n in (1, 2, 3))
    before = _row(env, first)
    assert before["entry_hash"] and before["tokens_before"] is None

    assert _usage(env, 1) is True  # a newer row exists: this used to break the chain

    assert _row(env, first) == before  # every column of the sealed row is unchanged
    usage = _usage_rows(env)
    assert len(usage) == 1 and str(usage[0]["event_id"]) == first
    assert usage[0]["event_entry_hash"] == before["entry_hash"] and len(usage[0]["usage_hash"]) == 64
    verdict = _verify(env)
    assert verdict["valid"] is True and verdict["total"] == 3 and verdict["broken_at"] is None, verdict
    assert _verify_usage(env)["valid"] is True


def test_usage_rows_are_hash_chained_and_tampering_is_reported_separately(env):
    ids = [_event(env, n) for n in (1, 2, 3, 4)]
    for n in (1, 2, 3, 4):
        assert _usage(env, n) is True
    rows = _usage_rows(env)
    assert [r["previous_usage_hash"] for r in rows] == [None] + [r["usage_hash"] for r in rows[:-1]]
    assert _verify_usage(env) == {"valid": True, "total": 4, "breaks": 0, "break_details": []}

    with env["factory"]() as db:  # edit one usage row
        set_workspace_rls(db, env["ws"])
        db.execute(SQL["tamper_edit"], {"t": 1, "id": rows[1]["id"]})
        db.commit()
    edited = _verify_usage(env)
    assert edited["valid"] is False and [b["kind"] for b in edited["break_details"]] == ["hash_mismatch"]
    assert edited["break_details"][0]["event_id"] == ids[1]

    with env["factory"]() as db:  # delete a middle usage row
        set_workspace_rls(db, env["ws"])
        db.execute(SQL["tamper_delete"], {"id": rows[2]["id"]})
        db.commit()
    deleted = _verify_usage(env)
    assert "chain_link" in {b["kind"] for b in deleted["break_details"]}
    assert _verify(env)["valid"] is True  # the event chain verdict is unaffected


# 2. spend continuity -------------------------------------------------------------------------

def test_spend_budget_trend_and_latency_match_legacy_in_place_backfill(env):
    """Same inputs, old behaviour (usage written onto the row) vs new (appended): same totals."""
    from app.modules.guard.adoption_metrics import _latency, _params
    from app.modules.guard.routers.events_query import cost_trend
    from app.modules.guard.routers.spend_budgets import _current_month_cost
    from app.modules.guard.routers.spend_summary import _get_spend_summary_inner

    cost = _expected_cost()
    legacy = env["other"]
    for n in (1, 2, 3):
        _event(env, n)
        _legacy_backfill(env, _event(env, n, ws=legacy), legacy, cost)
    for n in (1, 2, 3):
        assert _usage(env, n) is True

    now = datetime.now(timezone.utc)
    with env["factory"]() as db:
        new_s, old_s = (_get_spend_summary_inner(db, ws, None) for ws in (env["ws"], legacy))
        new_b, old_b = (_current_month_cost(db, uuid.UUID(ws), None) for ws in (env["ws"], legacy))
        new_t, old_t = (cost_trend(db=db, workspace_id=ws, period="daily", tz_offset=0) for ws in (env["ws"], legacy))
        new_l, old_l = (_latency(db, _params(uuid.UUID(ws), now - timedelta(days=1), now + timedelta(days=1)))
                        for ws in (env["ws"], legacy))
    assert new_s.total_cost_usd == pytest.approx(old_s.total_cost_usd) == pytest.approx(3 * cost)
    for s in (new_s, old_s):
        assert (s.total_tokens_before, s.total_tokens_after) == (3 * IN_TOK, 3 * OUT_TOK)
    assert new_s.events_today == old_s.events_today  # usage records are not extra events
    assert new_b == pytest.approx(old_b) == pytest.approx(3 * cost)
    assert sum(b["claude"] for b in new_t) == pytest.approx(sum(b["claude"] for b in old_t)) == pytest.approx(3 * cost, abs=1e-3)
    def _tool_view(rows):
        return [(r["source"], r["tool_or_model_duration_ms"]["samples"], r["tool_or_model_duration_ms"]["p50_ms"])
                for r in rows]
    assert _tool_view(new_l) == _tool_view(old_l)
    assert new_l and new_l[0]["tool_or_model_duration_ms"]["samples"] == 3
    assert new_l[0]["tool_or_model_duration_ms"]["p50_ms"] == 250.0


def test_event_with_legacy_in_place_usage_and_a_usage_row_counts_once(env):
    from app.modules.guard.models import GuardAuditEvent
    from app.modules.guard.routers.spend_budgets import _current_month_cost
    from app.modules.guard.routers.spend_summary import _get_spend_summary_inner
    from app.modules.guard.usage_fold import record_usage

    both = _event(env, 1)
    legacy_only = _event(env, 2)
    new_only = _event(env, 3)
    cost = _expected_cost()
    for event_id in (both, legacy_only):
        _legacy_backfill(env, event_id, env["ws"], cost)
    assert _usage(env, 3) is True
    with env["factory"]() as db:  # an event that already has in-place usage later gets a usage row too
        set_workspace_rls(db, env["ws"])
        event = db.get(GuardAuditEvent, uuid.UUID(both))
        assert record_usage(db, event, {"tokens_before": IN_TOK, "tokens_after": OUT_TOK, "tokens_saved": 0,
                                        "cost_usd_before": cost, "cost_usd_after": cost})
        db.commit()
    with env["factory"]() as db:
        summary = _get_spend_summary_inner(db, env["ws"], None)
        month = _current_month_cost(db, uuid.UUID(env["ws"]), None)
    assert new_only and summary.total_cost_usd == pytest.approx(3 * cost) and month == pytest.approx(3 * cost)
    assert (summary.total_tokens_before, summary.total_tokens_after) == (3 * IN_TOK, 3 * OUT_TOK)


# 3. activity / stream / detail ---------------------------------------------------------------

def test_activity_stream_and_detail_show_usage_on_the_original_event(env):
    from app.modules.guard.routers.events_query import _SSE_NIL_UUID, _fetch_new_events

    first = _event(env, 1)
    _event(env, 2)
    _usage(env, 1)
    rows = env["client"].get("/guard/events", params={"hook_session_id": SESSION}).json()
    by_id = {r["id"]: r for r in rows}
    e = by_id[first]
    assert (e["tokens_before"], e["tokens_after"]) == (IN_TOK, OUT_TOK)
    assert e["cost_usd_after"] == pytest.approx(_expected_cost())
    assert (e["duration_ms"], e["execution_status"], e["result_summary"]) == (250, "success", "ok")
    assert e["blast_radius"] == {"files": 1} and e["usage_status"] == "complete"
    assert len(rows) == 2  # the usage record is not an extra row in the feed
    other = [r for r in rows if r["id"] != first][0]
    assert other["tokens_before"] is None and other["cost_usd_after"] is None
    from app.modules.guard.event_usage import event_usage
    from app.modules.guard.models import GuardAuditEvent
    from app.modules.guard.usage_fold import attach_usage

    with env["factory"]() as db:  # the route's body: membership checks aside, it folds then reads the event
        set_workspace_rls(db, env["ws"])
        event = db.get(GuardAuditEvent, uuid.UUID(first))
        attach_usage(db, [event])
        detail = event_usage(db, event)
    assert detail["row"]["input_tokens"] == IN_TOK and detail["row"]["cost_usd"] == pytest.approx(_expected_cost())
    assert detail["row"]["state"] == "known"
    streamed, _cursor = _fetch_new_events(env["ws"], (datetime.now(timezone.utc) - timedelta(hours=1), _SSE_NIL_UUID))
    got = {s["id"]: s for s in streamed}
    assert got[first]["tokens_before"] == IN_TOK and got[first]["cost_usd_after"] == pytest.approx(_expected_cost())


# 4. idempotency -----------------------------------------------------------------------------

def test_retries_are_idempotent_and_do_not_double_count(env):
    from app.modules.guard.routers.spend_summary import _get_spend_summary_inner

    event_id = _event(env, 1)
    assert _usage(env, 1) is True
    assert _usage(env, 1) is False  # same PostToolUse delivered again
    assert _usage(env, 1, tokens_input=9, tokens_output=9) is False  # a different retry body cannot rewrite it
    usage = _usage_rows(env)
    assert len(usage) == 1 and usage[0]["tokens_before"] == IN_TOK and str(usage[0]["event_id"]) == event_id
    with env["factory"]() as db:
        assert _get_spend_summary_inner(db, env["ws"], None).total_cost_usd == pytest.approx(_expected_cost())
        set_workspace_rls(db, env["ws"])
        assert db.execute(SQL["count_usage"], {"id": event_id}).scalar() == 1


def test_repeated_tool_without_tool_use_id_attaches_to_next_unmatched_event(env):
    first, second = _event(env, 1), _event(env, 2)
    assert _usage(env, None) is True
    assert _usage(env, None) is True
    assert {str(u["event_id"]) for u in _usage_rows(env)} == {first, second}
    assert _usage(env, None) is False  # nothing left to attach to


# 5. tenant isolation and RLS -----------------------------------------------------------------

def test_usage_is_tenant_isolated_through_the_api(env):
    mine = _event(env, 1)
    theirs = _event(env, 1, ws=env["other"])
    assert _usage(env, 1, ws=env["other"]) is True
    assert [str(u["event_id"]) for u in _usage_rows(env, env["other"])] == [theirs]
    assert _usage_rows(env) == []  # the other tenant's usage never attached to (or appeared in) mine
    env["active"] = env["ws"]
    rows = env["client"].get("/guard/events", params={"hook_session_id": SESSION}).json()
    assert [r["id"] for r in rows] == [mine] and rows[0]["tokens_before"] is None
    env["active"] = env["other"]  # a caller authenticated for the other workspace cannot attach usage to mine
    body = {"workspace_id": env["ws"], "hook_session_id": SESSION, "tool_use_id": "tu-1", "tool_name": "Bash",
            "tokens_input": 1, "tokens_output": 1, "ai_tool": "claude_code"}
    assert env["client"].post("/guard/events/usage", json=body).status_code in (400, 403, 404)
    assert _usage_rows(env) == [] and _row(env, mine)["tokens_before"] is None


def test_rls_on_guard_event_usage_blocks_cross_workspace_read_and_write(env):
    mine = _event(env, 1)
    assert _usage(env, 1) is True
    other_event = _event(env, 1, ws=env["other"])
    with env["factory"]() as setup:  # a low-privilege role: superusers bypass RLS
        try:
            for key in ("mk_role", "grant_usage", "grant_table"):
                setup.execute(SQL[key])
            setup.commit()
        except DBAPIError:
            setup.rollback()
            pytest.skip("test database role cannot create the RLS probe role")
    with env["factory"]() as db:
        db.execute(SQL["set_role"])
        set_workspace_rls(db, env["other"])
        assert db.execute(SQL["count_usage"], {"id": mine}).scalar() == 0  # B cannot read A's usage
        with pytest.raises(DBAPIError):  # B cannot write usage into A's workspace
            db.execute(SQL["insert_usage"], {"id": uuid.uuid4(), "ws": env["ws"], "event": mine, "h": "x" * 64})
        db.rollback()
    with env["factory"]() as db:
        db.execute(SQL["set_role"])
        set_workspace_rls(db, env["ws"])
        assert db.execute(SQL["count_usage"], {"id": mine}).scalar() == 1  # A still reads its own
        assert db.execute(SQL["count_usage"], {"id": other_event}).scalar() == 0
        db.rollback()


# 6. export -------------------------------------------------------------------------------------

def test_export_keeps_hashed_columns_verifiable_and_carries_usage(env):
    from app.modules.guard.audit_chain import compute_v3
    from app.modules.guard.audit_export import stream_export

    first = _event(env, 1)
    _event(env, 2)
    _usage(env, 1)
    now = datetime.now(timezone.utc)
    body = "".join(stream_export(uuid.UUID(env["ws"]), now - timedelta(hours=1), now + timedelta(hours=1),
                                 None, None, "ndjson"))
    events = [r for r in (json.loads(line) for line in body.splitlines() if line) if r.get("id")]
    assert len(events) == 2
    for rec in events:  # offline verification: sealed hashed columns still hash to the stored entry_hash
        assert compute_v3(rec) == rec["entry_hash"]
    by_id = {r["id"]: r for r in events}
    assert by_id[first]["tokens_before"] is None
    usage = by_id[first]["usage"]
    assert usage["tokens_before"] == IN_TOK and usage["cost_usd_after"] == pytest.approx(_expected_cost())
    assert usage["event_entry_hash"] == by_id[first]["entry_hash"] and len(usage["usage_hash"]) == 64
    assert [r["usage"] for r in events if r["id"] != first] == [None]


def test_folded_event_has_one_row_per_event(env):
    from app.modules.guard.usage_fold import FoldedEvent

    for n in (1, 2):
        _event(env, n)
    _usage(env, 1)
    ws = uuid.UUID(env["ws"])
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        count = db.query(func.count(FoldedEvent.id)).filter(FoldedEvent.workspace_id == ws).scalar()
        cost = db.query(func.sum(FoldedEvent.cost_usd_after)).filter(FoldedEvent.workspace_id == ws).scalar()
    assert count == 2 and cost == pytest.approx(_expected_cost())
