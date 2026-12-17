"""#2839: verification walks past breaks, classifies them, lists segments, can start at a checkpoint (PostgreSQL)."""
from __future__ import annotations

import uuid

from sqlalchemy import text

from app.core.workspace_context import set_workspace_rls
from app.modules.guard.audit_retention import verify_audit_history
from tests.guard.test_audit_access_control_2688 import api  # noqa: F401
from tests.guard.test_audit_checkpoints import _append, _signer, chain_db  # noqa: F401
from tests.test_guard_approval_surfaces_postgres import db_factory  # noqa: F401

# One static, parameterised statement per tampered column; values are bind parameters.
UPDATES = {
    "duration_ms": text("UPDATE guard_audit_events SET duration_ms = :v WHERE id = :id"),
    "session_id": text("UPDATE guard_audit_events SET session_id = :v WHERE id = :id"),
    "decision": text("UPDATE guard_audit_events SET decision = :v WHERE id = :id"),
}
DELETE = text("DELETE FROM guard_audit_events WHERE id = :id")
IDS = text("SELECT id FROM guard_audit_events WHERE workspace_id = :ws ORDER BY ts, id")


def _ids(db, ws):
    return [row[0] for row in db.execute(IDS, {"ws": str(ws)}).all()]


def _seed_named(factory, ws, names):
    from app.modules.guard.models import GuardAuditEvent, chain_begin, chain_seal

    with factory() as db:
        set_workspace_rls(db, str(ws))
        for name in names:
            ts, previous = chain_begin(db, uuid.UUID(str(ws)))
            db.add(chain_seal(GuardAuditEvent(
                workspace_id=uuid.UUID(str(ws)), ai_tool="claude_code", tool_call=name, source="hook",
                decision="allowed", ts=ts, previous_hash=previous, input_summary="x")))
            db.flush()
        db.commit()


def test_service_reports_every_break_and_segments(chain_db):  # noqa: F811
    factory, ws = chain_db
    _append(factory, ws, 6)
    with factory() as db:
        ids = _ids(db, ws)
        db.execute(UPDATES["duration_ms"], {"v": 9, "id": ids[1]})
        db.execute(UPDATES["session_id"], {"v": str(uuid.uuid4()), "id": ids[1]})
        db.execute(UPDATES["decision"], {"v": "blocked", "id": ids[4]})
        db.commit()
        result = verify_audit_history(db, ws)
    assert result["valid"] is False and result["total"] == 6
    assert (result["explained_breaks"], result["unexplained_breaks"]) == (1, 1)
    explained, unexplained = result["breaks"]
    assert explained["classification"] == "known_post_seal_mutation"
    assert explained["fields"] == ["duration_ms", "session_id"] and explained["position"] == 2
    assert unexplained["kind"] == "entry_hash_mismatch" and unexplained["position"] == 5
    assert [s["rows"] for s in result["segments"]] == [1, 2, 1]
    assert result["verified_continuously_since"] == result["segments"][-1]["from"]
    assert result["broken_at"] is not None and result["evidence"] == "chained"


def test_service_deleted_row_is_a_gap_and_later_rows_verify(chain_db):  # noqa: F811
    factory, ws = chain_db
    _append(factory, ws, 5)
    with factory() as db:
        db.execute(DELETE, {"id": _ids(db, ws)[2]})
        db.commit()
        result = verify_audit_history(db, ws)
    assert [b["kind"] for b in result["breaks"]] == ["gap"] and result["unexplained_breaks"] == 1
    assert [s["rows"] for s in result["segments"]] == [2, 2]


def test_service_clean_chain_is_valid_with_single_segment(chain_db):  # noqa: F811
    factory, ws = chain_db
    _append(factory, ws, 4)
    with factory() as db:
        result = verify_audit_history(db, ws)
    assert result["valid"] is True and result["breaks_total"] == 0
    assert [s["rows"] for s in result["segments"]] == [4]
    assert result["verified_continuously_since"] == result["segments"][0]["from"]
    assert result["checkpoint_anchor"] == {"requested": False, "used": False}


def test_from_checkpoint_starts_after_signed_head_so_old_break_does_not_mask(chain_db):  # noqa: F811
    from app.modules.guard import audit_signing as sg

    factory, ws = chain_db
    _append(factory, ws, 3)
    assert sg.take_checkpoint(ws, _signer(), session_factory=factory) is not None
    _append(factory, ws, 2)
    with factory() as db:
        db.execute(UPDATES["decision"], {"v": "blocked", "id": _ids(db, ws)[0]})
        db.commit()
        full = verify_audit_history(db, ws)
        anchored = verify_audit_history(db, ws, from_checkpoint=True)
    assert full["valid"] is False and full["unexplained_breaks"] == 1
    assert anchored["checkpoint_anchor"]["used"] is True and anchored["total"] == 2
    assert anchored["valid"] is True and anchored["breaks_total"] == 0
    assert [s["rows"] for s in anchored["segments"]] == [2]


def test_from_checkpoint_without_checkpoint_falls_back_to_full_walk(chain_db):  # noqa: F811
    factory, ws = chain_db
    _append(factory, ws, 2)
    with factory() as db:
        result = verify_audit_history(db, ws, from_checkpoint=True)
    assert result["valid"] is True and result["total"] == 2
    assert result["checkpoint_anchor"]["used"] is False
    assert "GUARD_AUDIT_CHECKPOINT_BACKEND" in result["checkpoint_anchor"]["reason"]


def test_same_ts_rows_in_hash_link_order_are_explained_not_unexplained(chain_db):  # noqa: F811
    from datetime import datetime, timezone

    from app.modules.guard.audit_chain import compute_v3
    from app.modules.guard.models import GuardAuditEvent

    factory, ws = chain_db
    _append(factory, ws, 2)
    first_id, second_id = sorted([uuid.uuid4(), uuid.uuid4()], reverse=True)  # link order opposes id order
    ts = datetime(2099, 1, 1, tzinfo=timezone.utc)
    with factory() as db:
        previous = db.execute(text("SELECT entry_hash FROM guard_audit_events ORDER BY ts DESC, id DESC LIMIT 1")).scalar()
        for row_id in (first_id, second_id):
            values = {"id": row_id, "workspace_id": ws, "ts": ts, "ai_tool": "claude_code", "source": "hook",
                      "tool_call": "__guard_load_incident", "decision": "allowed", "hash_version": 3,
                      "previous_hash": previous}
            values["entry_hash"] = previous = compute_v3(values)
            db.execute(GuardAuditEvent.__table__.insert().values(**values))
        db.commit()
        result = verify_audit_history(db, ws)
    assert result["unexplained_breaks"] == 0 and result["explained_breaks"] == 1
    assert [b["kind"] for b in result["breaks"]] == ["position_order_mismatch"]
    assert [s["rows"] for s in result["segments"]] == [4] and result["valid"] is False


def test_endpoints_return_breaks_with_permission_and_tenant_isolation(api, db_factory):  # noqa: F811
    client, state, roles, ws_a, ws_b = api
    state["user"] = roles["security"]
    _seed_named(db_factory, ws_a, ["a1", "a2", "a3"])
    _seed_named(db_factory, ws_b, ["b1", "b2"])
    with db_factory() as db:
        set_workspace_rls(db, ws_a)
        ids = _ids(db, ws_a)
        db.execute(UPDATES["duration_ms"], {"v": 7, "id": ids[0]})
        db.execute(UPDATES["decision"], {"v": "blocked", "id": ids[2]})
        db.commit()
    for path in ("/guard/verify/chain", "/guard/events/audit/verify"):
        body = client.get(path).json()
        assert body["valid"] is False
        assert (body["explained_breaks"], body["unexplained_breaks"]) == (1, 1)
        assert [b["classification"] for b in body["breaks"]] == ["known_post_seal_mutation", "unexplained"]
        assert body["segments"] and body["verified_continuously_since"] is None
        assert "'b1'" not in str(body) and body["breaks_omitted"] == 0
    state["ws"] = ws_b  # a member of A has no access to B's rows or break details
    assert client.get("/guard/verify/chain").status_code == 403
    state["user"], state["ws"] = roles["viewer"], ws_a
    assert client.get("/guard/verify/chain").status_code == 403
    state["user"] = roles["security"]
    anchored = client.get("/guard/verify/chain", params={"from_checkpoint": "true"}).json()
    assert anchored["checkpoint_anchor"]["used"] is False
