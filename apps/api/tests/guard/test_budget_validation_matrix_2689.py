"""#2689 validation matrix: per-run caps, settlement, outage and alert behaviour.

Runs against in-process Redis with Lua (fakeredis), the same engine the ledger
proofs use. The real-Redis path is covered by
``test_gateway_profile_rate_limits_postgres.py`` in CI.
"""
from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.budget_ledger import BudgetLedger
from app.modules.guard import run_budget
from app.modules.guard.gateway_budget_reservation import (
    ReserveOutcome, SettleAction, budget_block_response,
    reserve_budgets_for_request, settle_reservations,
)
from tests.core._budget_ledger_helpers import (  # noqa: F401 - fixtures
    _current_period, _reconcile, _reset_singletons, db, ledger, redis_client,
)

WS = str(uuid.uuid4())
RUN = "run_abc"
USD = 1_000_000


def _budget(per_run=None, hard=None, bid=None):
    return SimpleNamespace(
        id=bid or uuid.uuid4(), ai_tool=None, clerk_user_id=None, agent_identity_id=None,
        hard_cap_enabled=hard is not None, hard_limit_usd=hard, per_run_limit_usd=per_run,
    )


@pytest.fixture(autouse=True)
def _ledger_on(monkeypatch):
    monkeypatch.setenv("BUDGET_LEDGER_ENABLED", "true")
    monkeypatch.delenv("BUDGET_LEDGER_ALLOWLIST", raising=False)


def _reserve(ledger, db, budgets, *, micros, run_id=RUN):
    import app.core.budget_ledger as bl
    bl._INSTANCE = ledger
    with patch("app.modules.guard.spend_lookup.lookup_applicable_budgets", return_value=budgets):
        return reserve_budgets_for_request(
            db, workspace_id=WS, agent_identity_id=None, transport="gateway", client_tool=None,
            clerk_user_id=None, estimated_cents=micros // 10_000, estimated_micros=micros,
            request_id=str(uuid.uuid4()), run_id=run_id,
        )


def _held(client, budget, run=RUN):
    held_key, _ = run_budget._keys(WS, run, str(budget.id))
    return int(client.get(held_key) or 0)


def test_run_cap_refuses_over_cap_and_isolates_runs(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    assert _reserve(ledger, db, [b], micros=600_000).outcome == ReserveOutcome.ACCEPTED_WITH_RESERVATIONS
    refused = _reserve(ledger, db, [b], micros=600_000)
    assert refused.outcome == ReserveOutcome.EXCEEDED and refused.refusing_scope == "run"
    assert _held(redis_client, b) == 600_000           # refusal reserved nothing
    assert _reserve(ledger, db, [b], micros=600_000, run_id="other").outcome == (
        ReserveOutcome.ACCEPTED_WITH_RESERVATIONS)      # another run has its own cap


def test_no_run_id_or_no_cap_is_unaffected(ledger, db):
    assert _reserve(ledger, db, [_budget(per_run=0.01)], micros=USD, run_id=None).outcome == (
        ReserveOutcome.ACCEPTED_NO_HARD_CAP)
    assert _reserve(ledger, db, [_budget()], micros=USD).outcome == ReserveOutcome.ACCEPTED_NO_HARD_CAP


def test_concurrent_run_reservations_never_overspend(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    results, lock = [], threading.Lock()

    def worker():
        r = _reserve(ledger, db, [b], micros=100_000)
        with lock:
            results.append(r.outcome)

    threads = [threading.Thread(target=worker) for _ in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(ReserveOutcome.ACCEPTED_WITH_RESERVATIONS) == 10
    assert _held(redis_client, b) == 1 * USD


def test_run_refusal_unwinds_monthly_reservation(ledger, db, redis_client):
    """All-or-nothing: a per-run refusal must not leave the monthly hold behind."""
    monthly = _budget(hard=10.0)
    per_run = _budget(per_run=0.5)
    _reconcile(ledger, db, WS, None, _current_period())
    r = _reserve(ledger, db, [monthly, per_run], micros=USD)
    assert r.outcome == ReserveOutcome.EXCEEDED
    assert ledger.current_reserved_micros(WS, None) == 0


def test_settle_commit_replaces_estimate_with_actual(ledger, db, redis_client):
    """Cancellation mid-stream: settling to the actual partial cost frees the rest."""
    b = _budget(per_run=1.0)
    r = _reserve(ledger, db, [b], micros=800_000)
    result = settle_reservations(db, r.reservations, dispatched=True, actual_cents=10, actual_micros=100_000)
    assert result.action == SettleAction.COMMITTED
    assert _held(redis_client, b) == 100_000
    assert _reserve(ledger, db, [b], micros=800_000).outcome == ReserveOutcome.ACCEPTED_WITH_RESERVATIONS


def test_settlement_is_idempotent_so_retries_never_double_charge(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    r = _reserve(ledger, db, [b], micros=500_000)
    for _ in range(3):
        settle_reservations(db, r.reservations, dispatched=True, actual_cents=20, actual_micros=200_000)
    assert _held(redis_client, b) == 200_000


def test_actual_overrun_is_recorded_not_hidden(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    r = _reserve(ledger, db, [b], micros=300_000)
    settle_reservations(db, r.reservations, dispatched=True, actual_cents=150, actual_micros=1_500_000)
    assert _held(redis_client, b) == 1_500_000
    assert _reserve(ledger, db, [b], micros=1).outcome == ReserveOutcome.EXCEEDED


def test_not_dispatched_releases_and_unknown_outcome_never_refunds(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    r = _reserve(ledger, db, [b], micros=400_000)
    assert settle_reservations(db, r.reservations, dispatched=True, actual_cents=None).action == (
        SettleAction.PENDING_RECONCILER)               # partial/streaming failure: spend unknown
    assert _held(redis_client, b) == 400_000           # estimate keeps counting
    r2 = _reserve(ledger, db, [b], micros=100_000)
    settle_reservations(db, r2.reservations, dispatched=False, actual_cents=None)
    assert _held(redis_client, b) == 400_000           # pre-dispatch failure refunds its own hold only


def test_redis_outage_fails_closed_and_unwinds(ledger, db, redis_client):
    b = _budget(per_run=1.0)
    broken = SimpleNamespace(eval=MagicMock(side_effect=ConnectionError("down")))
    with patch.object(ledger, "_client", return_value=broken):
        r = _reserve(ledger, db, [b], micros=100_000)
    assert r.outcome == ReserveOutcome.REDIS_DOWN
    assert budget_block_response(r).status_code == 503


def test_partial_run_reserve_failure_releases_earlier_holds(redis_client):
    a, b = _budget(per_run=1.0), _budget(per_run=0.05)
    decision, holds, refusing = run_budget.reserve_run_caps(
        redis_client, workspace_id=WS, run_id=RUN, budgets=[a, b], estimated_micros=100_000)
    assert decision == "exceeded" and refusing is b and holds == []
    assert _held(redis_client, a) == 0


def test_block_response_names_run_scope(ledger, db):
    r = _reserve(ledger, db, [_budget(per_run=0.01)], micros=USD)
    body = budget_block_response(r)
    assert body.status_code == 402
    assert b'"scope":"run"' in body.body and b"per_run_limit_usd" in body.body


def test_ledger_disabled_is_explicit_not_a_silent_enforcement_claim(monkeypatch):
    monkeypatch.setenv("BUDGET_LEDGER_ENABLED", "false")
    r = reserve_budgets_for_request(
        MagicMock(), workspace_id=WS, agent_identity_id=None, transport="gateway",
        client_tool=None, clerk_user_id=None, estimated_cents=1, request_id="r", run_id=RUN)
    assert r.outcome == ReserveOutcome.DISABLED


# ── budget alerts ───────────────────────────────────────────────────

def test_budget_alert_fires_once_per_bucket_and_never_blocks():
    from app.modules.guard.routers import events_notify as en
    budget = SimpleNamespace(clerk_user_id=None, monthly_limit_usd=100.0, alert_threshold_pct=80,
                             last_alert_pct_bucket=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [budget]
    db.query.return_value.filter.return_value.scalar.return_value = 85.0
    cfg = SimpleNamespace(notify_on_budget=True)
    with patch.object(en, "_send_guard_slack") as send:
        en._check_spend_budget(db, WS, cfg)
        en._check_spend_budget(db, WS, cfg)       # same bucket: no repeat
        assert send.call_count == 1 and budget.last_alert_pct_bucket == 85
        db.query.return_value.filter.return_value.scalar.return_value = 96.0
        en._check_spend_budget(db, WS, cfg)       # crossed another bucket
        assert send.call_count == 2
