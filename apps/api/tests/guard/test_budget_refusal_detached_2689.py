"""A budget refusal must not read the ORM row after its session closes (#2689).

Live check on 2026-12-17: a per-run cap refusal returned 500 because the 402
builder read expired attributes of a detached budget row.
"""
from __future__ import annotations

import json

from app.modules.guard import gateway_budget_reservation as R


class _ClosableBudget:
    """Stands in for an ORM row: attribute reads fail once the session closes."""

    def __init__(self, **fields):
        object.__setattr__(self, "_fields", fields)
        object.__setattr__(self, "closed", False)

    def __getattr__(self, name):
        if object.__getattribute__(self, "closed"):
            raise RuntimeError("DetachedInstanceError: session closed")
        return object.__getattribute__(self, "_fields")[name]


def _refusal(budget, scope=None):
    result = R.ReserveBudgetsResult(
        outcome=R.ReserveOutcome.EXCEEDED,
        refusing_budget=R._budget_snapshot(budget),
        refusing_scope=scope,
        error="per-run budget cap exceeded",
    )
    object.__setattr__(budget, "closed", True)
    return result


def test_run_cap_refusal_builds_402_after_session_close():
    budget = _ClosableBudget(id="b1", ai_tool=None, hard_limit_usd=25000.0, per_run_limit_usd=0.000001)
    response = R.budget_block_response(_refusal(budget, scope="run"))
    assert response.status_code == 402
    body = json.loads(response.body)
    assert body["refusing_budget"] == {
        "ai_tool": None, "hard_limit_usd": 25000.0, "scope": "run", "per_run_limit_usd": 0.000001,
    }


def test_monthly_refusal_builds_402_after_session_close():
    budget = _ClosableBudget(id="b2", ai_tool="codex", hard_limit_usd=10.0, per_run_limit_usd=None)
    response = R.budget_block_response(_refusal(budget))
    assert response.status_code == 402
    assert json.loads(response.body)["refusing_budget"] == {"ai_tool": "codex", "hard_limit_usd": 10.0}


def test_snapshot_of_no_budget_is_none():
    assert R._budget_snapshot(None) is None
