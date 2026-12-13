"""Pre-0.20 CLI approval polling can never proceed (#2687).

Real PostgreSQL and the real approval service. conduct-cli 0.11 - 0.19 sent
raw surface ``claude_code_hook`` to ``POST /guard/approvals`` and then polled
``GET /guard/approvals/{id}`` until ``status`` was approved, rejected or
timed_out; ``approved`` meant "run the tool" and nothing was consumed. The
server now answers that flow with a terminal rejected row. Upgraded clients,
and approvers listing and deciding, are unaffected.
"""
from __future__ import annotations

import pytest

from app.modules.guard import approval as approval_mod
from app.modules.guard import approval_constants as C
from tests.test_guard_approval_surfaces_postgres import (  # noqa: F401
    _approve_latest,
    _create,
    api,
    db_factory,
)

LEGACY_SURFACE = "claude_code_hook"


@pytest.fixture(autouse=True)
def _approver_role(api):  # noqa: F811
    """Deciding needs a decider role; the shared fixture resolves none."""
    from app.core import auth
    from app.main import app
    app.dependency_overrides[auth.get_user_workspace_role] = lambda: "admin"
    yield
    app.dependency_overrides.pop(auth.get_user_workspace_role, None)


def _old_client_outcome(client, created: dict) -> str:
    """The 0.14.x - 0.19.x hook's decision logic, minus the sleep."""
    request_id = created.get("id")
    if not request_id:
        return "unavailable"  # old clients allow this under fail_open: must never happen
    resp = client.get(f"/guard/approvals/{request_id}")
    status = resp.json().get("status", "pending") if resp.status_code == 200 else "pending"
    return status if status in ("approved", "rejected", "timed_out") else "pending"


def test_old_client_flow_is_refused_and_never_proceeds(api, db_factory, monkeypatch):  # noqa: F811
    client, identity = api
    identity["ws"] = db_factory.workspace()
    notified: list[str] = []
    monkeypatch.setattr(approval_mod, "dispatch_approval_notifications",
                        lambda _db, row: notified.append(str(row.id)))

    first = _create(client, LEGACY_SURFACE)
    assert first.status_code == 201
    body = first.json()
    assert body["decision"] == "denied" and body["status"] == "rejected" and not body["consumed"]
    assert body["id"] and body["url"].endswith(body["id"])
    assert "conduct guard sync" in body["message"] and ">=0.20.0" in body["reason"]
    assert body["surface"] == C.LEGACY_SURFACE_LABEL and body["client_wait_sec"] == 0
    assert _old_client_outcome(client, body) == "rejected"
    assert notified == []

    # An approver cannot turn the refused request into an approval.
    decide = client.post(f"/guard/approvals/{body['id']}/decide", json={"decision": "approved"})
    assert decide.status_code == 409
    # Every old-client retry is refused again; none ever reads "approved".
    for _ in range(3):
        again = _create(client, LEGACY_SURFACE).json()
        assert again["decision"] == "denied" and again["id"] != body["id"]
        assert _old_client_outcome(client, again) == "rejected"


def test_old_client_cannot_ride_an_approval_from_the_new_flow(api, db_factory):  # noqa: F811
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    pending = _create(client, "claude-code").json()
    _approve_latest(db_factory, ws)
    legacy = _create(client, LEGACY_SURFACE).json()
    assert legacy["decision"] == "denied" and legacy["id"] != pending["id"]
    assert _old_client_outcome(client, legacy) == "rejected"
    # The approval is still unused and goes to the upgraded client, once.
    assert _create(client, "claude-code").json()["decision"] == "proceed"
    assert _create(client, "claude-code").json()["decision"] == "pending"


def test_refusal_does_not_block_the_upgraded_client(api, db_factory):  # noqa: F811
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    assert _create(client, LEGACY_SURFACE).json()["decision"] == "denied"
    created = _create(client, "claude-code").json()
    assert created["decision"] == "pending" and created["client_wait_sec"] == 240
    # The hyphenated alias is a normalized label, not the legacy marker.
    assert _create(client, "claude-code-hook").json()["id"] == created["id"]
    _approve_latest(db_factory, ws)
    assert _create(client, "claude-code").json()["decision"] == "proceed"
    assert _create(client, "claude-code").json()["decision"] == "pending"


def test_approver_list_and_decide_are_unaffected(api, db_factory):  # noqa: F811
    client, identity = api
    identity["ws"] = db_factory.workspace()
    legacy_id = _create(client, LEGACY_SURFACE).json()["id"]
    pending_id = _create(client, "cursor").json()["id"]

    pending = client.get("/guard/approvals?status=pending").json()
    assert [i["id"] for i in pending["items"]] == [pending_id]
    rejected = {i["id"]: i for i in client.get("/guard/approvals?status=rejected").json()["items"]}
    assert rejected[legacy_id]["state"] == "rejected"
    assert rejected[legacy_id]["surface"] == C.LEGACY_SURFACE_LABEL
    detail = client.get(f"/guard/approvals/{legacy_id}").json()
    assert detail["status"] == "rejected" and "conduct guard sync" in detail["decided_reason"]

    decided = client.post(f"/guard/approvals/{pending_id}/decide", json={"decision": "approved"})
    assert decided.status_code == 200
    assert _create(client, "cursor").json()["decision"] == "proceed"
