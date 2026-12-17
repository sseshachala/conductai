"""Budget refusals reach the Guard events feed with or without a durable row (#2829).

Runs against PostgreSQL in an isolated schema (same pattern as
test_gateway_audit_chain_postgres.py); skips when PostgreSQL is unavailable.
"""
from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.config import settings
from app.modules.guard import gateway_lifecycle as lifecycle
from app.modules.guard.gateway_budget_reservation import ReserveBudgetsResult, ReserveOutcome
from app.modules.guard.gateway_phase_reserve import open_audit_and_reserve


@pytest.fixture
def feed_db():
    url = settings.sqlalchemy_database_url
    if not url.startswith("postgresql"):
        pytest.skip("needs PostgreSQL")
    import app.main  # noqa: F401 - register ORM relationships
    schema = "bud_ref_" + uuid4().hex[:12]
    admin = create_engine(url)
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
            for table in ("guard_audit_events", "guard_policy_cache"):
                conn.execute(text(f'CREATE TABLE "{schema}".{table} '
                                  f"(LIKE public.{table} INCLUDING DEFAULTS)"))
    except Exception as exc:  # noqa: BLE001
        admin.dispose()
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _call(ws: str) -> SimpleNamespace:
    return SimpleNamespace(
        workspace_id=ws, clerk_user_id="user_1", ai_tool="claude-code", provider="anthropic",
        model="claude-x", body={"messages": []}, routing_meta=None, user_email=None,
        agent_identity_id=str(uuid4()), prompt_summary="hi", hook_session_id=None,
        run_id=None, workflow=None, workflow_id=None, client_request_id=None,
        request=SimpleNamespace(url=SimpleNamespace(path="/gateway/v1/anthropic/v1/messages")),
        started=time.monotonic(), durable=None, durable_row_id=None, audit_request_id=None,
        reservations=[],
    )


def _events(factory, ws: str):
    from app.routers.governance import get_recent_events
    with factory() as db:
        return get_recent_events(limit=50, decision=None, from_dt=None, to_dt=None,
                                 before=None, db=db, workspace_id=ws, _="ok")


@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("outcome,scope,rule", [
    (ReserveOutcome.EXCEEDED, "run", "guard.budget_run_cap_exceeded"),
    (ReserveOutcome.EXCEEDED, None, "guard.budget_cap_exceeded"),
    (ReserveOutcome.REDIS_DOWN, None, "guard.budget_ledger_unavailable"),
])
@pytest.mark.asyncio
async def test_refusal_is_one_blocked_event_in_feed(feed_db, durable, outcome, scope, rule):
    from app.guard import audit
    ws = str(uuid4())
    result = ReserveBudgetsResult(outcome=outcome, refusing_scope=scope, error="cap hit")
    with patch.object(audit, "SessionLocal", feed_db), \
            patch.object(settings.__class__, "durable_audit_enabled_for", lambda self, w: durable), \
            patch.object(lifecycle, "reserve_budgets_for_request", lambda **kw: result):
        response = await open_audit_and_reserve(_call(ws))
    assert response is not None and response.status_code in (402, 503)
    events = _events(feed_db, ws)
    assert [(e.decision, e.rule_id) for e in events] == [("blocked", rule)]
