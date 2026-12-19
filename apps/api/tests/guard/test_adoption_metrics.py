"""Adoption metrics (#2682): dedup, synthetic exclusion, windows, tenancy, opt-out.

DB cases run on PostgreSQL in a throwaway schema and skip when it is unreachable.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

WS = uuid.uuid4()
OTHER = uuid.uuid4()
CANARY = "c0de5afe-1a2b-4c3d-9e4f-0123456789ab"
AS_OF = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)  # Wednesday
TABLES = ("guard_audit_events", "workspaces", "guard_member_config", "guard_inbox", "guard_config",
          "telemetry_events", "guard_event_usage", "guard_adoption_daily", "guard_adoption_user_daily",
          "guard_adoption_rollup_state")


def test_endpoint_requires_view_all_permission_and_workspace():
    from app.core.auth import get_workspace_id
    from app.modules.guard.routers.adoption_metrics import router
    route = next(r for r in router.routes if getattr(r, "path", "") == "/guard/metrics/adoption")
    deps = [d.call for d in route.dependant.dependencies]
    assert "guard.activity.view_all" in {getattr(c, "__conduct_permission__", None) for c in deps}
    assert get_workspace_id in deps


@pytest.fixture
def db():
    import app.main  # noqa: F401
    from app.core.config import settings

    schema = "adopt_" + uuid.uuid4().hex
    admin = create_engine(settings.sqlalchemy_database_url)
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
    except Exception:
        pytest.skip("PostgreSQL unavailable")
    engine = create_engine(settings.sqlalchemy_database_url,
                           connect_args={"options": f"-csearch_path={schema},public"})
    try:
        with engine.begin() as conn:
            for table in TABLES:
                conn.execute(text(f"CREATE TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS INCLUDING INDEXES)"))
        session = sessionmaker(bind=engine)()
        session.execute(text("INSERT INTO workspaces (id, name, created_at, updated_at, is_approved, plan) "
                             "VALUES (:i, 'a', :c, :c, true, 'free')"),
                        {"i": str(WS), "c": AS_OF - timedelta(days=30)})
        session.commit()
        yield session
        session.close()
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _ev(db, *, user="alice", tool="claude-code", decision="allowed", days_ago=0.0, ws=WS,
        session=None, meta=None, dur=None, source="hook", identity=None):
    from app.modules.guard.models import GuardAuditEvent
    db.add(GuardAuditEvent(id=uuid.uuid4(), workspace_id=ws, ai_tool=tool, source=source, decision=decision,
                           clerk_user_id=user, agent_identity_id=identity, hook_session_id=session,
                           routing_meta=meta, duration_ms=dur, ts=AS_OF - timedelta(days=days_ago)))
    db.commit()


def _compute(db, ws=WS, weeks=4):
    from app.modules.guard.adoption_metrics import compute_adoption_metrics
    return compute_adoption_metrics(db, ws, weeks=weeks, as_of=AS_OF)


def _active(out):
    return {w["week_start"]: w for w in out["weekly_active_protected_agents"]}


def test_agent_is_deduplicated_within_week_and_counted_per_surface(db):
    for _ in range(5):
        _ev(db, days_ago=0.1)                       # same agent, many events
    _ev(db, user="alice", tool="cursor", days_ago=0.1)   # same user, other surface = other agent
    _ev(db, user="bob", days_ago=0.1)
    week = _active(_compute(db))["2026-12-14"]
    assert week["protected_agents"] == 3


def test_synthetic_events_never_count_as_protected(db):
    _ev(db, user="carol", session=CANARY, days_ago=0.1)
    _ev(db, user="dave", meta={"verification": {"installation_id": "x" * 64}}, days_ago=0.1)
    _ev(db, user="erin", tool="guard.verify", decision="verify_run", days_ago=0.1)
    out = _compute(db)
    week = _active(out)["2026-12-14"]
    assert week["protected_agents"] == 0 and week["synthetic_agents"] == 3
    assert out["first_result"]["first_enforced_at"] is None
    assert out["first_result"]["first_verification_at"] is not None
    assert out["conversion"]["protected"] == 0


def test_unattributable_and_non_enforced_events_excluded(db):
    _ev(db, user=None, days_ago=0.1)
    _ev(db, user="frank", decision="error", days_ago=0.1)
    week = _active(_compute(db))["2026-12-14"]
    assert week["protected_agents"] == 0 and week["unattributed_events"] == 1


def test_identity_attribution_dedupes_across_users(db):
    ident = str(uuid.uuid4())
    _ev(db, user="a", identity=ident, days_ago=0.1)
    _ev(db, user="b", identity=ident, days_ago=0.2)
    assert _active(_compute(db))["2026-12-14"]["protected_agents"] == 1


def test_window_excludes_old_weeks_and_future(db):
    _ev(db, days_ago=60)
    out = _compute(db, weeks=2)
    assert out["weekly_active_protected_agents"] == []


def test_seven_day_retention_uses_mature_cohorts_only(db):
    _ev(db, user="kept", days_ago=20); _ev(db, user="kept", days_ago=12)       # day 8: retained
    _ev(db, user="gone", days_ago=20); _ev(db, user="gone", days_ago=19)       # only day 1
    _ev(db, user="new", days_ago=3)                                            # immature
    r = _compute(db)["retention"]
    assert (r["mature_cohort_agents"], r["retained_agents"], r["immature_agents_excluded"]) == (2, 1, 1)
    assert r["seven_day_retention"] == 0.5


def test_retention_missing_data_is_null_not_zero(db):
    assert _compute(db)["retention"]["seven_day_retention"] is None


def test_first_result_and_funnel(db):
    db.execute(text("INSERT INTO guard_member_config (workspace_id, clerk_user_id, member_token, active, assigned_by) "
                    "VALUES (:w,'alice','t1',true,'user'),(:w,'bob','t2',true,'user'),(:w,'cy','t3',true,'user')"),
               {"w": str(WS)})
    db.commit()
    _ev(db, user="alice", decision="blocked", days_ago=10)
    _ev(db, user="bob", session=CANARY, days_ago=9)           # installed, not protected
    out = _compute(db)
    assert out["first_result"]["seconds_to_first_enforced"] == 20 * 86400
    assert out["first_result"]["first_block_at"] is not None
    c = out["conversion"]
    assert (c["signed_up"], c["installed"], c["protected"]) == (3, 2, 1)
    assert c["install_to_protected"] == 0.5 and c["signup_to_protected"] == round(1 / 3, 4)


def test_false_positive_override_latency_reliability(db):
    from app.modules.guard.models import GuardInbox
    for reason in ("false_positive", "expected"):
        db.add(GuardInbox(workspace_id=WS, dedup_key=reason, rule_id="r", source="hook", severity="high",
                          status="resolved", resolved_reason=reason, first_seen_at=AS_OF - timedelta(days=1)))
    db.commit()
    for d in (10, 20, 30):
        _ev(db, user=f"u{d}", dur=d, days_ago=0.5)
    _ev(db, user="u0", decision="blocked", days_ago=0.5)
    _ev(db, user="u0", decision="approved", days_ago=0.4)
    _ev(db, user="u0", decision="error", days_ago=0.3)
    out = _compute(db)
    assert out["false_positives"]["false_positive_rate_of_resolved"] == 0.5
    assert out["false_positives"]["approved_overrides"] == 1
    lat = out["latency"][0]
    assert lat["tool_or_model_duration_ms"] == {"samples": 3, "p50_ms": 20.0, "p95_ms": 29.0}
    assert lat["decision_overhead_ms"] == {"samples": 0, "p50_ms": None, "p95_ms": None, "sampled": False}
    rel = out["reliability"]
    assert rel["error_decisions"] == 1 and rel["error_rate"] == round(1 / 6, 4)


def test_other_workspace_is_isolated_and_output_has_no_identifiers(db):
    _ev(db, user="zed@example.test", ws=OTHER, days_ago=0.1)
    _ev(db, user="alice@example.test", days_ago=0.1)
    out = _compute(db)
    assert _active(out)["2026-12-14"]["protected_agents"] == 1
    blob = str(out)
    assert "example.test" not in blob and str(OTHER) not in blob


def test_telemetry_opt_out_does_not_affect_metrics(db):
    # Metrics read audit rows only; the opt-in CLI telemetry table is never consulted.
    _ev(db, days_ago=0.1)
    db.execute(text("DELETE FROM telemetry_events"))
    db.commit()
    assert _active(_compute(db))["2026-12-14"]["protected_agents"] == 1


def test_decision_overhead_is_reported_separately_from_tool_duration(db):
    for ms, dur in ((5, 9000), (15, 100), (25, 100), ("junk", 100)):
        _ev(db, user=f"u{ms}", meta={"decision_ms": ms}, dur=dur, days_ago=0.5)
    _ev(db, user="old", meta={"decision_ms": 400}, dur=7, days_ago=8)            # previous week
    _ev(db, user="canary", session=CANARY, meta={"decision_ms": 1}, days_ago=0.5)  # synthetic: excluded
    rows = {r["week_start"]: r for r in _compute(db)["latency"]}
    cur, prev = rows["2026-12-14"], rows["2026-12-07"]
    assert cur["decision_overhead_ms"] == {"samples": 3, "p50_ms": 15.0, "p95_ms": 24.0, "sampled": False}  # "junk" ignored
    assert cur["tool_or_model_duration_ms"]["samples"] == 4 and cur["tool_or_model_duration_ms"]["p95_ms"] > 5000
    assert prev["decision_overhead_ms"]["p50_ms"] == 400.0 and prev["source"] == "hook"


def test_reliability_counts_unavailable_blocks_and_tool_timeouts(db):
    from app.modules.guard.models import GuardAuditEvent
    db.add(GuardAuditEvent(id=uuid.uuid4(), workspace_id=WS, ai_tool="claude-code", source="hook",
                           decision="blocked", rule_id="guard-unavailable", clerk_user_id="a",
                           execution_status="timeout", ts=AS_OF - timedelta(days=1)))
    db.commit()
    _ev(db, user="b", days_ago=1)
    rel = _compute(db)["reliability"]
    assert rel["fail_closed_unavailable_blocks"] == 1 and rel["tool_timeouts"] == 1
    assert rel["tool_timeout_rate"] == 0.5


def test_empty_workspace_returns_nulls_not_zero_rates(db):
    out = _compute(db)
    assert out["weekly_active_protected_agents"] == [] and out["latency"] == []
    assert out["conversion"]["signup_to_protected"] is None
    assert out["reliability"]["error_rate"] is None and out["false_positives"]["override_rate_of_gated"] is None
    assert out["first_result"]["seconds_to_first_enforced"] is None


def test_telemetry_rows_and_opt_out_never_change_metrics(db):
    _ev(db, days_ago=0.1)
    before = _compute(db)
    db.execute(text("INSERT INTO telemetry_events (workspace_id, tool, version, event_type, message) "
                    "VALUES (:w, 'conduct-cli', '1', 'info', 'm')"), {"w": str(WS)})
    db.commit()
    assert _compute(db) == before   # opted-in telemetry is ignored; opting out cannot remove evidence


def test_metrics_read_no_content_columns():
    import inspect
    from app.modules.guard import adoption_metrics, adoption_metrics_constants, adoption_metrics_scan
    source = (inspect.getsource(adoption_metrics) + inspect.getsource(adoption_metrics_constants)
              + inspect.getsource(adoption_metrics_scan))
    for column in ("input_summary", "rule_message", "result_summary", "blast_radius", "user_email",
                   "evaluated_rules", "tool_call", "telemetry_events"):
        assert column not in source, column


def test_hook_event_decision_ms_is_bounded():
    from pydantic import ValidationError
    from app.modules.guard.routers.events_common import HookEvent
    base = {"workspace_id": str(WS), "ai_tool": "claude-code", "tool_call": "Bash", "decision": "allowed"}
    assert HookEvent(**base, decision_ms=12).decision_ms == 12
    assert HookEvent(**base).decision_ms is None
    for bad in (-1, 10**9):
        with pytest.raises(ValidationError):
            HookEvent(**base, decision_ms=bad)


def test_decision_overhead_is_sampled_beyond_the_limit_and_flagged(db, monkeypatch):
    from app.modules.guard import adoption_metrics
    monkeypatch.setattr(adoption_metrics, "DECISION_SAMPLE_LIMIT", 20)
    for i in range(200):
        _ev(db, user=f"s{i}", meta={"decision_ms": 10}, dur=5, days_ago=0.5)
    row = _compute(db)["latency"][0]
    assert row["decision_overhead_ms"]["sampled"] is True
    assert 0 < row["decision_overhead_ms"]["samples"] < 200
    assert row["decision_overhead_ms"]["p50_ms"] == 10.0
    assert row["tool_or_model_duration_ms"]["samples"] == 200      # tool duration is exact, never sampled


def test_adoption_sql_is_not_string_built():
    import inspect
    from app.modules.guard import (
        adoption_metrics, adoption_metrics_rollup_job, adoption_metrics_rollup_read, adoption_metrics_rollup_write,
        adoption_metrics_scan, adoption_metrics_util)
    for module in (adoption_metrics, adoption_metrics_scan, adoption_metrics_rollup_job,
                   adoption_metrics_rollup_read, adoption_metrics_rollup_write, adoption_metrics_util):
        source = inspect.getsource(module)
        # The only raw text is one fixed, parameterless SET LOCAL; everything else is SQLAlchemy Core.
        raw = [line for line in source.splitlines() if "sa.text(" in line]
        assert all("SET LOCAL work_mem = '32MB'" in line and not line.strip().startswith(("f", "text(f"))
                   and "sa.text(f" not in line for line in raw)
        assert "import text" not in source and 'f"""' not in source


def test_section_timings_are_logged_without_workspace_data(db, monkeypatch):
    from app.modules.guard import adoption_metrics
    logs = []

    class _Log:
        def info(self, event, **fields):
            logs.append({"event": event, **fields})
    monkeypatch.setattr(adoption_metrics, "log", _Log())
    from app.core.config import settings
    monkeypatch.setattr(settings, "guard_adoption_rollup_enabled", False)  # raw-path sections only
    _ev(db, user="logged-user@example.test", days_ago=0.1)
    _compute(db)
    sections = {e["section"]: e for e in logs if e.get("event") == "guard.adoption_metrics.section"}
    assert set(sections) == {"totals", "weekly_active", "conversion", "retention", "false_positives", "latency"}
    assert all(isinstance(e["ms"], int) for e in sections.values())
    assert "example.test" not in str(logs)
    assert any(e.get("event") == "guard.adoption_metrics.computed" and "total_ms" in e for e in logs)
