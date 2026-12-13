"""Approver list/detail expose the lifecycle the UI and CLI show (#2687 slice 2).

Real PostgreSQL. ``state`` distinguishes approved (unused) from used
(consumed once), revoked (who, when, why) and expired; ``requester_actor``
is the bound requester with machine fingerprints shortened; the stored
snapshot stays redacted.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.modules.guard import approval_binding as binding
from app.modules.guard.models import GuardApprovalRequest
from tests.test_guard_approval_surfaces_postgres import (  # noqa: F401
    _approve_latest,
    _create,
    api,
    db_factory,
)


def _by_id(client, status="all"):
    body = client.get(f"/guard/approvals?status={status}&limit=200").json()
    return {item["id"]: item for item in body["items"]}, body["counts"]


def test_list_reports_used_revoked_and_expired_states(api, db_factory):  # noqa: F811
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    used = _create(client, "cursor", {"command": "deploy a"}).json()["id"]
    _approve_latest(db_factory, ws)
    assert _create(client, "cursor", {"command": "deploy a"}).json()["decision"] == "proceed"
    approved = _create(client, "cursor", {"command": "deploy b"}).json()["id"]
    _approve_latest(db_factory, ws)
    revoked = _create(client, "cursor", {"command": "deploy c"}).json()["id"]
    assert client.post(f"/guard/approvals/{revoked}/revoke", json={"reason": "wrong window"}).status_code == 200
    expired = _create(client, "cursor", {"command": "deploy d"}).json()["id"]
    with db_factory() as db:
        db.query(GuardApprovalRequest).filter(GuardApprovalRequest.id == uuid.UUID(expired)).update(
            {"timeout_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        db.commit()

    items, counts = _by_id(client)
    assert {i: items[i]["state"] for i in (used, approved, revoked, expired)} == {
        used: "used", approved: "approved", revoked: "revoked", expired: "expired"}
    assert items[used]["consumed_at"] and items[approved]["consumed_at"] is None
    assert items[revoked]["revoked_reason"] == "wrong window" and items[revoked]["revoked_at"]
    assert items[used]["requester_actor"] == "user:hook-user" and items[used]["surface"] == "cursor"
    assert items[used]["timeout_at"]
    assert (counts["approved"], counts["used"], counts["revoked"], counts["timed_out"]) == (1, 1, 1, 1)

    assert list(_by_id(client, "used")[0]) == [used]
    assert list(_by_id(client, "approved")[0]) == [approved]
    detail = client.get(f"/guard/approvals/{revoked}").json()
    assert detail["state"] == "revoked" and detail["revoked_reason"] == "wrong window"


def test_list_shortens_machine_fingerprint_and_keeps_snapshot_redacted(api, db_factory):  # noqa: F811
    client, identity = api
    ws = identity["ws"] = db_factory.workspace()
    secret = "sk-ant-api03-" + "A" * 40
    with db_factory() as db:
        gate = binding.gate(db, workspace_id=ws, actor=binding.actor_key(None, "machine-token-value"),
                            surface="cursor", rule={"id": "r1"}, tool_name="bash",
                            tool_input={"command": f"curl -H 'x-api-key: {secret}'"}, notify=False)
    item = _by_id(client)[0][str(gate.row.id)]
    assert item["requester_actor"].startswith("token:") and len(item["requester_actor"]) == len("token:") + 12
    assert secret not in str(item)
