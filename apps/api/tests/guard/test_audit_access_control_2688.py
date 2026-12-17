"""#2688: audit verification and export are permission-gated and tenant-isolated (real PostgreSQL, real RBAC).

Needs the migrated RBAC seed (``platform.audit_log.view`` for security and admin). Runs in CI's
API job; skips locally without a dedicated test database (see ``db_factory``).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core import auth
from app.core.workspace_context import set_workspace_rls
from tests.test_guard_approval_surfaces_postgres import db_factory  # noqa: F401

PERMISSION = "platform.audit_log.view"
VERIFY_PATHS = ("/guard/verify/chain", "/guard/events/audit/verify")
EXPORT_PATH = "/guard/events/export"
SECRET_TOOL = "tenant-b-only-tool"
# /guard/verify/chain reports ``events_checked``; /guard/events/audit/verify reports ``total``.
COUNT_FIELD = {"/guard/verify/chain": "events_checked", "/guard/events/audit/verify": "total"}


def _seed_events(factory, ws: str, tool: str, count: int) -> None:
    from app.modules.guard.models import GuardAuditEvent, chain_begin, chain_seal

    with factory() as db:
        set_workspace_rls(db, ws)
        for _ in range(count):
            ts, previous = chain_begin(db, uuid.UUID(ws))
            db.add(chain_seal(GuardAuditEvent(
                workspace_id=uuid.UUID(ws), ai_tool="claude_code", tool_call=tool, source="hook",
                decision="allowed", ts=ts, previous_hash=previous, input_summary="x")))
            db.flush()
        db.commit()


@pytest.fixture
def api(db_factory, monkeypatch, real_require_permission):  # noqa: F811
    from app.main import app

    ws_a, ws_b = db_factory.workspace(), db_factory.workspace()
    members: list[str] = []
    with db_factory() as db:
        for role in ("viewer", "developer", "security", "admin"):
            uid = f"u-{role}-{uuid.uuid4().hex[:8]}"
            members.append(uid)
            db.execute(text("INSERT INTO workspace_users (workspace_id, clerk_user_id, role, joined_at) "
                            "VALUES (:ws, :uid, :role, :joined)"),
                       {"ws": ws_a, "uid": uid, "role": role, "joined": datetime.now(timezone.utc)})
        db.commit()
    roles = {uid.split("-")[1]: uid for uid in members}
    state = {"user": roles["admin"], "ws": ws_a}
    app.dependency_overrides[auth.get_workspace_id] = lambda: state["ws"]
    app.dependency_overrides[auth.get_user_id] = lambda: state["user"]
    app.dependency_overrides[auth._bearer] = lambda: None
    # The conftest installs a permissive factory at import time: swap each audit route's captured
    # dependency for the real permission check.
    # FastAPI 0.141 nests included routers (``_IncludedRouter``), so scan the routers that own
    # the audit routes rather than ``app.routes``.
    from app.modules.guard.routers import events_export, events_query, verify

    overridden = []
    for route in (*events_export.router.routes, *events_query.router.routes, *verify.router.routes):
        if getattr(route, "path", "").endswith(("/verify/chain", "/audit/verify", "/events/export")):
            for dep in route.dependant.dependencies:
                if getattr(dep.call, "__conduct_permission__", None) == PERMISSION:
                    app.dependency_overrides[dep.call] = auth.require_permission(PERMISSION)
                    overridden.append(dep.call)
    assert len(overridden) == 3, "verify and export routes must declare " + PERMISSION
    try:
        yield TestClient(app, raise_server_exceptions=False), state, roles, ws_a, ws_b
    finally:
        for key in (auth.get_workspace_id, auth.get_user_id, auth._bearer, *overridden):
            app.dependency_overrides.pop(key, None)
        with db_factory() as db:
            db.execute(text("DELETE FROM workspace_users WHERE workspace_id = :ws"), {"ws": ws_a})
            db.commit()


def _export(client):
    now = datetime.now(timezone.utc)
    return client.get(EXPORT_PATH, params={"since": (now - timedelta(days=1)).isoformat(),
                                           "until": (now + timedelta(days=1)).isoformat()})


@pytest.mark.parametrize("role", ["viewer", "developer"])
def test_insufficient_role_is_denied_verify_and_export(api, role):
    client, state, roles, *_ = api
    state["user"] = roles[role]
    for path in VERIFY_PATHS:
        assert client.get(path).status_code == 403
    assert _export(client).status_code == 403


@pytest.mark.parametrize("role", ["security", "admin"])
def test_audit_log_roles_can_verify_and_export(api, db_factory, role):  # noqa: F811
    client, state, roles, ws_a, _ = api
    state["user"] = roles[role]
    _seed_events(db_factory, ws_a, "own-tool", 2)
    for path in VERIFY_PATHS:
        body = client.get(path).json()
        assert body["valid"] is True and body[COUNT_FIELD[path]] == 2
    chain = client.get(VERIFY_PATHS[0]).json()
    assert chain["evidence"] == "chained" and chain["unchained_rows"] == 0
    assert _export(client).status_code == 200


def test_empty_workspace_reports_no_evidence_not_a_clean_pass(api):
    client, state, roles, *_ = api
    state["user"] = roles["security"]
    body = client.get(VERIFY_PATHS[0]).json()
    assert body["events_checked"] == 0 and body["evidence"] == "none"


def test_cross_tenant_read_is_denied_and_never_leaks_rows(api, db_factory):  # noqa: F811
    client, state, roles, ws_a, ws_b = api
    _seed_events(db_factory, ws_b, SECRET_TOOL, 3)
    # A security member of workspace A pointing the request at workspace B is not a member there.
    state["user"], state["ws"] = roles["security"], ws_b
    for path in VERIFY_PATHS:
        assert client.get(path).status_code == 403
    assert _export(client).status_code == 403
    # In their own workspace they see only their own (empty) history.
    state["ws"] = ws_a
    assert client.get(VERIFY_PATHS[0]).json()["events_checked"] == 0
    exported = _export(client)
    assert exported.status_code == 200 and SECRET_TOOL not in exported.text
