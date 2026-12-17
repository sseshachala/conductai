"""Request origin on audit events, end to end on the PostgreSQL test database.

Hook ingest, gateway writer, hash-chain independence, capture_client_ip, the
list filters, block receipt and the session origin view. Skips without the
dedicated test database (CI: ``API - lint + migrate + test``). SQL is fixed
text with bind parameters.
"""
from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.workspace_context import set_workspace_rls
from tests.test_guard_approval_surfaces_postgres import db_factory  # noqa: F401

SESSION = "origin-session-1"
USER = "user_origin"

SQL = {
    "event": text("SELECT * FROM guard_audit_events WHERE id = :id"),
    "set_origin": text("UPDATE guard_audit_events SET client_ip = :ip, device_id = :dev, "
                       "client_version = :ver WHERE id = :id"),
    "set_capture": text("UPDATE guard_config SET capture_client_ip = :v WHERE workspace_id = :ws"),
    "del_events": text("DELETE FROM guard_audit_events WHERE workspace_id = :ws"),
    "del_sessions": text("DELETE FROM guard_sessions WHERE workspace_id = :ws"),
    "del_config": text("DELETE FROM guard_config WHERE workspace_id = :ws"),
    "del_member": text("DELETE FROM workspace_users WHERE workspace_id = :ws AND clerk_user_id = :uid"),
}


@pytest.fixture
def env(db_factory, monkeypatch):  # noqa: F811
    from app.core import auth
    from app.main import app
    from app.modules.guard.models import GuardConfig
    from app.modules.guard.routers import events_ingest

    ws = db_factory.workspace()
    with db_factory() as db:
        db.add(GuardConfig(workspace_id=uuid.UUID(ws), invite_code=uuid.uuid4().hex[:16],
                           slug="o-" + uuid.uuid4().hex[:8]))
        db.execute(text("INSERT INTO workspace_users (workspace_id, clerk_user_id, role) "
                        "VALUES (:ws, :uid, 'admin')"), {"ws": ws, "uid": USER})
        db.commit()
    app.dependency_overrides[events_ingest._hook_authenticated_workspace] = lambda: (ws, USER)
    app.dependency_overrides[auth.get_workspace_id] = lambda: ws
    app.dependency_overrides[auth.get_user_id] = lambda: USER
    app.dependency_overrides[auth._bearer] = lambda: None
    state = {"ws": ws, "factory": db_factory, "client": TestClient(app)}
    try:
        yield state
    finally:
        for dep in (events_ingest._hook_authenticated_workspace, auth.get_workspace_id,
                    auth.get_user_id, auth._bearer):
            app.dependency_overrides.pop(dep, None)
        with db_factory() as db:
            for key in ("del_events", "del_sessions", "del_config"):
                db.execute(SQL[key], {"ws": ws})
            db.execute(SQL["del_member"], {"ws": ws, "uid": USER})
            db.commit()


def _post(env, **over) -> str:
    body = {"workspace_id": env["ws"], "ai_tool": "claude_code", "tool_call": "Bash",
            "decision": "allowed", "input_summary": "ls", "hook_session_id": SESSION,
            "hostname": "Sudhi-MBP", "os_info": "macOS 15", "device_id": "dev-abc",
            "client_version": "2.1.3", **over}
    r = env["client"].post("/guard/events", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _row(env, event_id: str) -> dict:
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        return dict(db.execute(SQL["event"], {"id": event_id}).mappings().one())


def _verify(env) -> dict:
    from app.modules.guard.audit_retention import verify_audit_history
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        return verify_audit_history(db, env["ws"])


def test_hook_ingest_stores_origin_fields(env):
    row = _row(env, _post(env))
    assert (row["hostname"], row["os_info"], row["device_id"], row["client_version"]) == (
        "Sudhi-MBP", "macOS 15", "dev-abc", "2.1.3")
    assert row["client_ip"]  # the transport peer (TestClient reports "testclient")
    assert _verify(env)["valid"] is True


def test_hook_ingest_sanitises_and_caps(env):
    row = _row(env, _post(env, hostname="evil\x00\nhost" + "h" * 400, device_id="d" * 300))
    assert "\x00" not in row["hostname"] and "\n" not in row["hostname"]
    assert len(row["hostname"]) == 255 and len(row["device_id"]) == 64
    assert _verify(env)["valid"] is True


def test_origin_fields_outside_hash_chain(env):
    ids = [_post(env) for _ in range(3)]
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        db.execute(SQL["set_origin"], {"id": ids[0], "ip": "198.51.100.9", "dev": "other", "ver": "9.9.9"})
        db.commit()
    result = _verify(env)
    assert result["valid"] is True and result["total"] == 3


def test_capture_client_ip_off_stores_no_ip(env):
    with env["factory"]() as db:
        db.execute(SQL["set_capture"], {"v": False, "ws": env["ws"]})
        db.commit()
    row = _row(env, _post(env))
    assert row["client_ip"] is None and row["hostname"] == "Sudhi-MBP"
    assert _verify(env)["valid"] is True


def test_gateway_writer_stores_origin_and_chain_verifies(env):
    from app.guard import audit
    from app.modules.guard.request_origin import origin_from_headers, set_current_origin
    headers = {"x-conductai-session-id": "gw-sess", "x-conductai-hostname": "gw-host",
               "x-conductai-os": "linux 6", "x-conductai-device-id": "dev-gw",
               "user-agent": "claude-cli/2.1.3 (external, cli)"}
    set_current_origin(origin_from_headers(headers, "73.1.2.3"))
    try:
        with patch.object(audit, "SessionLocal", env["factory"]):
            audit.record(env["ws"], USER, "claude-code", "anthropic", "claude-x", "allowed", None, 3,
                         body={}, response_bytes=b"{}", hook_session_id="gw-sess")
            with env["factory"]() as db:
                db.execute(SQL["set_capture"], {"v": False, "ws": env["ws"]})
                db.commit()
            audit.record(env["ws"], USER, "claude-code", "anthropic", "claude-x", "allowed", None, 3,
                         body={}, response_bytes=b"{}")
    finally:
        set_current_origin(None)
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        rows = db.execute(text("SELECT hostname, os_info, device_id, client_version, client_ip, hook_session_id "
                               "FROM guard_audit_events WHERE workspace_id = :ws AND source = 'gateway' "
                               "ORDER BY ts"), {"ws": env["ws"]}).all()
    assert tuple(rows[0]) == ("gw-host", "linux 6", "dev-gw", "2.1.3", "73.1.2.3", "gw-sess")
    assert rows[1].client_ip is None and rows[1].hostname == "gw-host"  # capture off drops only the IP
    assert _verify(env)["valid"] is True


def test_list_filters_and_response_fields(env):
    a = _post(env, hostname="host-a", device_id="dev-a", hook_session_id="s-a")
    _post(env, hostname="host-b", device_id="dev-b", hook_session_id="s-b")
    client = env["client"]
    for query, expected in (("hostname=host-a", a), ("device_id=dev-a", a), ("hook_session_id=s-a", a)):
        data = client.get(f"/guard/events?{query}").json()
        assert [e["id"] for e in data] == [expected], query
    only = client.get("/guard/events?hostname=host-a").json()[0]
    assert only["os_info"] == "macOS 15" and only["client_version"] == "2.1.3" and only["device_id"] == "dev-a"
    assert only["client_ip"]


def test_block_receipt_includes_origin(env):
    event_id = _post(env, decision="blocked", rule_id="r1")
    data = env["client"].get(f"/guard/blocks/{event_id}").json()
    assert data["hostname"] == "Sudhi-MBP" and data["os_info"] == "macOS 15"
    assert data["client_version"] == "2.1.3" and data["client_ip"] and data["hook_session_id"] == SESSION


def test_session_origin_view(env):
    _post(env, tool_call="Bash")
    _post(env, tool_call="Read")
    data = env["client"].get(f"/guard/events/sessions/{SESSION}/origin").json()
    assert data["origin"]["hostname"] == "Sudhi-MBP" and data["event_count"] == 2
    assert data["sources"] == {"hook": 2} and len(data["events"]) == 2
    assert env["client"].get("/guard/events/sessions/nope/origin").status_code == 404


def test_devices_view(env):
    _post(env, hostname="host-a", device_id="dev-a", os_info="macOS 15")
    _post(env, hostname="host-a", device_id="dev-a")
    _post(env, hostname="host-b", device_id="dev-b")
    data = {d["device_id"]: d for d in env["client"].get("/guard/events/devices").json()}
    assert set(data) == {"dev-a", "dev-b"}
    assert data["dev-a"]["event_count"] == 2 and data["dev-a"]["hostname"] == "host-a"
