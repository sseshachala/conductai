"""Per-run spend caps on the existing reserve and settle path (#2689).

A budget row may carry ``per_run_limit_usd``. When a request names a run, the
gateway reserves its estimated cost against that run's counter in the same
atomic step as the monthly reservations: a Lua script checks and increments
one Redis counter, so concurrent requests of one run cannot overspend.

Holds travel in the same ``reservations`` list as ledger reservations and are
settled by ``settle_reservations``. Outage behaviour is fail closed: if Redis
cannot confirm capacity the request is refused. Run counters live only in
Redis and expire after ``RUN_CAP_TTL_SECONDS``; a Redis flush mid-run resets
that run's tally (documented in docs/modules/conductguard/spend_controls.md).
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

import structlog

from app.modules.guard import run_budget_constants as C

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RunCapHold:
    reservation_id: str
    workspace_id: str
    held_key: str
    res_key: str
    budget_id: str
    estimated_micros: int
    per_run_limit_usd: float
    # Shape-compatible with ledger Reservation for list consumers.
    ai_tool: str = "_run"

    @property
    def estimated_cents(self) -> int:
        return self.estimated_micros // 10_000


def _keys(workspace_id: str, run_id: str, budget_id: str) -> tuple[str, str]:
    digest = hashlib.sha256(run_id[: C.RUN_ID_MAX_LEN].encode()).hexdigest()[:32]
    base = f"{C.RUN_KEY_PREFIX}:{{{workspace_id}}}:{budget_id}:{digest}"
    return f"{base}:held", f"{base}:res"


def reserve_run_caps(client, *, workspace_id: str, run_id: str | None, budgets,
                     estimated_micros: int):
    """Reserve against every applicable per-run cap, all or nothing.

    Returns ``(decision, holds, refusing_budget)`` where decision is
    ``"accepted"``, ``"exceeded"`` or ``"redis_down"``.
    """
    candidates = [
        b for b in budgets
        if (getattr(b, "per_run_limit_usd", None) or 0) > 0
    ] if run_id else []
    holds: list[RunCapHold] = []
    if not candidates or estimated_micros <= 0:
        return "accepted", holds, None
    for budget in candidates:
        held_key, res_key = _keys(workspace_id, run_id, str(budget.id))
        cap = int(round(float(budget.per_run_limit_usd) * C.MICROS_PER_USD))
        rid = uuid.uuid4().hex
        try:
            ok, _held = client.eval(C.RESERVE_SCRIPT, 2, held_key, res_key, rid,
                                    estimated_micros, cap, C.RUN_CAP_TTL_SECONDS)
        except Exception:  # noqa: BLE001 - unknown capacity means refuse
            log.warning("guard.run_budget.redis_unavailable", workspace_id=workspace_id)
            release_run_holds(client, holds)
            return "redis_down", [], budget
        if int(ok) != 1:
            release_run_holds(client, holds)
            return "exceeded", [], budget
        holds.append(RunCapHold(rid, workspace_id, held_key, res_key, str(budget.id),
                                estimated_micros, float(budget.per_run_limit_usd)))
    return "accepted", holds, None


def release_run_holds(client, holds) -> None:
    for hold in holds:
        try:
            client.eval(C.RELEASE_SCRIPT, 2, hold.held_key, hold.res_key, hold.reservation_id,
                        C.RUN_CAP_TTL_SECONDS)
        except Exception:  # noqa: BLE001 - the key TTL bounds a leaked hold
            log.warning("guard.run_budget.release_failed", reservation_id=hold.reservation_id)


def commit_run_holds(client, holds, actual_micros: int) -> None:
    for hold in holds:
        try:
            client.eval(C.COMMIT_SCRIPT, 2, hold.held_key, hold.res_key, hold.reservation_id,
                        max(0, int(actual_micros)), C.RUN_CAP_TTL_SECONDS)
        except Exception:  # noqa: BLE001 - the hold stays open and keeps counting
            log.warning("guard.run_budget.commit_failed", reservation_id=hold.reservation_id)
