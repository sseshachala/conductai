"""Custom rules can choose their enforcement gates (POST /guard/policies)."""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

WS = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def client():
    from app.core.auth import get_user_id, get_workspace_id
    from app.core.database import get_db
    from app.main import app

    db = MagicMock()
    db.get.return_value = None  # no existing rule with this id
    added = []
    db.add.side_effect = added.append

    def refresh(row):  # what the database fills in on insert
        row.created_at = row.updated_at = datetime.now(timezone.utc)

    db.refresh.side_effect = refresh
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_workspace_id] = lambda: WS
    app.dependency_overrides[get_user_id] = lambda: "user_test"
    try:
        yield TestClient(app, raise_server_exceptions=False), added
    finally:
        app.dependency_overrides.clear()


def _create(client, **fields):
    return client.post("/guard/policies", json={"rule_id": "canary", "action": "block",
                                                 "match_pattern": "CANARY-2686", **fields})


def test_response_rule_is_placed_where_the_gateway_reads_it(client):
    http, added = client
    response = _create(http, persona="gateway", gates=["response"])
    assert response.status_code == 201, response.text
    row = added[0]
    assert row.persona == "proxy"
    assert row.body["gates"] == ["response"]
    assert {"proxy", "gateway"} <= set(row.body["persona_affinity"])
    assert response.json()["gates"] == ["response"]

    from app.modules.guard.policy_engine import build_from_inputs
    rules = build_from_inputs(
        {"custom_rules": [{"rule_id": row.rule_id, "persona": row.persona, "body": row.body}]},
        "proxy", datetime.now(timezone.utc),
    )
    assert [(r["id"], r["gates"]) for r in rules] == [("canary", ["response"])]


def test_without_gates_behaviour_is_unchanged(client):
    http, added = client
    assert _create(http).status_code == 201
    row = added[0]
    assert row.persona == "agent" and "gates" not in row.body
    assert row.body["persona_affinity"] == ["agent", "gateway"]


def test_action_gate_keeps_the_agent_persona(client):
    http, added = client
    assert _create(http, gates=["action"]).status_code == 201
    assert added[0].persona == "agent" and added[0].body["gates"] == ["action"]


@pytest.mark.parametrize("fields,fragment", [
    ({"gates": []}, "non-empty subset"),
    ({"gates": ["output"]}, "unknown: ['output']"),
    ({"gates": ["response"]}, "set persona"),  # default persona "agent"
    ({"gates": ["action", "response"], "persona": "proxy"}, "separate rules"),
])
def test_invalid_gates_are_rejected(client, fields, fragment):
    http, added = client
    response = _create(http, **fields)
    assert response.status_code == 422
    assert fragment in response.json()["detail"]
    assert not added
