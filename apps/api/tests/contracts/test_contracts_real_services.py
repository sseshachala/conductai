"""Contracts against real approval/audit paths on Postgres (E01-S04, #2681).

Reuses the approval-surface fixtures (real approval service, real DB).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.contracts import build_event, Actor, Correlation, Provenance
from app.contracts.entities import ApprovalRef, evidence_from_audit_row
from app.modules.guard.models import GuardAuditEvent
from tests.test_guard_approval_surfaces_postgres import (  # noqa: F401
    _approve_latest, _create, api, db_factory,
)


def test_real_approval_list_items_conform_and_tenant_isolated(api, db_factory):  # noqa: F811
    client, identity = api
    ws_a = identity["ws"] = db_factory.workspace()
    secret = "sk-" + "ant-api03-" + "Z" * 40
    created = _create(client, "cursor", {"command": "deploy", "api_key": secret}).json()
    items = client.get("/guard/approvals?status=all").json()["items"]
    assert [i["id"] for i in items] == [created["id"]]
    ref = ApprovalRef.model_validate({k: items[0][k] for k in ApprovalRef.model_fields})
    assert str(ref.workspace_id) == ws_a and ref.status == "pending"
    assert secret not in str(items)  # stored snapshot is redacted

    identity["ws"] = ws_b = db_factory.workspace()
    assert client.get("/guard/approvals?status=all").json()["items"] == []
    assert client.get(f"/guard/approvals/{created['id']}").status_code in (403, 404)
    assert ws_b != ws_a


def test_real_audit_row_maps_to_evidence_and_event_redacts(db_factory):  # noqa: F811
    ws = db_factory.workspace()
    with db_factory() as db:
        row = GuardAuditEvent(
            workspace_id=uuid.UUID(ws), ai_tool="claude-code", source="hook", decision="blocked",
            rule_id="demo-rule", tool_call="bash", ts=datetime.now(timezone.utc),
            entry_hash="ab" * 32, hash_version=3)
        db.add(row)
        db.commit()
        db.refresh(row)
        ev = evidence_from_audit_row(row)
        assert ev.kind == "audit_event" and str(ev.workspace_id) == ws and ev.hash_version == 3
        secret = "sk-" + "ant-api03-" + "Q" * 40
        event = build_event(
            event_id=row.id, event_type="guard.decision.recorded", workspace_id=row.workspace_id,
            actor=Actor(type="user", id=row.clerk_user_id or "unknown"),
            correlation=Correlation(request_id=str(row.id)),
            provenance=Provenance(source=row.source, emitter="guard.audit"),
            payload={"decision": row.decision, "rule_id": row.rule_id, "authorization": secret})
        assert event.redaction.state == "redacted" and secret not in event.model_dump_json()
