"""Hook-auth endpoints that take a workspace id from the request must check it
against the caller (``authorize_hook_workspace``).

Runs against Postgres; skips when it is unreachable.
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

HERE = Path(__file__).resolve()
APPS_API = HERE.parent.parent
if str(APPS_API) not in sys.path:
    sys.path.insert(0, str(APPS_API))

from app.core.config import settings  # noqa: E402


def _db_is_reachable() -> bool:
    try:
        import sqlalchemy
        engine = sqlalchemy.create_engine(settings.sqlalchemy_database_url, connect_args={"connect_timeout": 3})
        with engine.connect():
            pass
        return True
    except Exception:  # noqa: BLE001 - any connection failure means skip
        return False


if not _db_is_reachable():
    pytest.skip("Postgres unreachable", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from app.core.auth import authorize_hook_workspace  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402


@pytest.fixture()
def two_workspaces():
    db = SessionLocal()
    now = datetime.now(timezone.utc)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    owner_a, member_a = f"user_a_{a[:8]}", f"user_m_{a[:8]}"
    org_b = f"org_b_{b[:8]}"
    for ws, owner, org in ((a, owner_a, None), (b, f"user_b_{b[:8]}", org_b)):
        db.execute(text(
            "INSERT INTO workspaces (id, name, owner_id, clerk_org_id, plan, is_approved, created_at, updated_at) "
            "VALUES (:id, 'scope-test', :o, :org, 'free', true, :now, :now)"),
            {"id": ws, "o": owner, "org": org, "now": now})
    db.execute(text("INSERT INTO workspace_users (workspace_id, clerk_user_id, role, joined_at) "
                    "VALUES (:ws, :u, 'developer', :now)"), {"ws": a, "u": member_a, "now": now})
    db.commit()
    try:
        yield db, a, b, owner_a, member_a, org_b
    finally:
        db.execute(text("DELETE FROM workspaces WHERE id IN (:a, :b)"), {"a": a, "b": b})
        db.commit()
        db.close()


def test_token_workspace_matches(two_workspaces):
    db, a, *_ = two_workspaces
    authorize_hook_workspace(db, a, a)


def test_member_owner_and_org_allowed(two_workspaces):
    db, a, b, owner_a, member_a, org_b = two_workspaces
    authorize_hook_workspace(db, owner_a, a)
    authorize_hook_workspace(db, member_a, a)
    authorize_hook_workspace(db, org_b, b)


@pytest.mark.parametrize("case", ["other_token_ws", "non_member", "other_org", "bad_id"])
def test_cross_workspace_denied(two_workspaces, case):
    db, a, b, owner_a, member_a, org_b = two_workspaces
    principal, target = {
        "other_token_ws": (a, b),
        "non_member": (member_a, b),
        "other_org": (org_b, a),
        "bad_id": (a, "not-a-uuid"),
    }[case]
    with pytest.raises(HTTPException) as exc:
        authorize_hook_workspace(db, principal, target)
    assert exc.value.status_code == 403


def test_sync_endpoint_rejects_other_workspace(two_workspaces):
    from app.modules.guard.routers import policies_read
    db, a, b, *_ = two_workspaces
    with pytest.raises(HTTPException) as exc:
        policies_read.sync_policies(workspace_id=b, db=db, _auth=a, authorization="Bearer cond_agt_x")
    assert exc.value.status_code == 403


def test_savings_endpoint_rejects_other_workspace(two_workspaces):
    from app.modules.guard.routers import savings
    db, a, b, *_ = two_workspaces
    body = savings.SavingsReport(workspace_id=b, member_email="x@example.com", period_end="2026-12-12T00:00:00Z")
    with pytest.raises(HTTPException) as exc:
        savings.record_savings(body=body, db=db, _auth_workspace_id=a)
    assert exc.value.status_code == 403
    n = db.execute(text("SELECT count(*) FROM guard_savings WHERE workspace_id = :b"), {"b": b}).scalar()
    assert n == 0
