"""Entity schemas, catalogue and fixtures (E01-S04, #2681). No DB."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.contracts import UnsupportedSchemaVersion, parse_event
from app.contracts.catalogue import build_catalogue
from app.contracts.entities import (
    ENTITY_MODELS, ApprovalRef, Decision, decision_from_policy,
)
from app.guard.policy import evaluate_composed
from app.guard.policy_types import PolicyAction, PolicyContext, PolicyDecision

FIX = Path(__file__).parent / "fixtures"
WS = UUID("11111111-1111-4111-8111-111111111111")


def _load(name):
    return json.loads((FIX / name).read_text())


class _Src:
    def __init__(self, name, action, rule_id=None):
        self.name, self._a, self._r = name, action, rule_id

    def evaluate(self, ctx):
        return PolicyDecision(action=self._a, source=self.name, rule_id=self._r, reason="t")


def _ctx():
    return PolicyContext(workspace_id=str(WS), provider="anthropic", model="m", body={})


def test_catalogue_covers_all_acceptance_entities():
    cat = build_catalogue()
    for name in ("Workspace", "Installation", "Identity", "Tool", "McpServer", "Permission",
                 "Policy", "Action", "Decision", "Finding", "Assessment", "Incident",
                 "Evidence", "Entitlement"):
        assert name in cat["entities"], name
        assert cat["entities"][name]["type"] == "object" or "$ref" in cat["entities"][name]
    assert "SecurityEvent" in cat["events"]
    assert cat["event_schema_version"] == "1.0"


def test_catalogue_is_deterministic_and_json_serialisable():
    assert json.dumps(build_catalogue(), sort_keys=True) == json.dumps(build_catalogue(), sort_keys=True)


def test_event_fixtures_against_schema():
    ev = parse_event(_load("security_event_valid.json"))
    assert ev.workspace_id == WS and ev.redaction.state == "not_required"
    assert parse_event(_load("security_event_future_minor.json")).schema_version == "1.7"
    with pytest.raises(UnsupportedSchemaVersion):
        parse_event(_load("security_event_unknown_major.json"))
    with pytest.raises(ValidationError):
        parse_event(_load("security_event_missing_workspace.json"))


def test_error_fixture_shapes_match_real_errors():
    err = _load("error_unsupported_version.json")
    with pytest.raises(UnsupportedSchemaVersion) as e:
        parse_event(_load("security_event_unknown_major.json"))
    assert err["error"] == type(e.value).__name__ and err["detail"] == str(e.value)


def test_secret_error_fixture_never_echoes_value():
    data = _load("security_event_valid.json")
    secret = "sk-" + "ant-api03-" + "A" * 40
    data["payload"] = {"password": secret}
    with pytest.raises(Exception) as e:
        parse_event(data)
    assert secret not in str(e.value) and "password" in str(e.value)
    fx = _load("error_secret_in_payload.json")
    assert fx["error"] == type(e.value).__name__ and fx["detail"] in str(e.value)


def test_decision_fixture_and_real_evaluator_output_agree():
    fixture = Decision.model_validate(_load("decision_valid.json"))
    real = evaluate_composed(_ctx(), sources=[_Src("rule", PolicyAction.ALLOW),
                                              _Src("rule", PolicyAction.BLOCK, "demo-rule")])
    got = decision_from_policy(real, WS)
    assert got.action == fixture.action == PolicyAction.BLOCK
    assert got.outcome == fixture.outcome == "blocked" and got.rule_id == fixture.rule_id
    assert got.workspace_id == WS


@pytest.mark.parametrize("action,outcome", [(PolicyAction.ALLOW, "allowed"), (PolicyAction.WARN, "warned"),
                                            (PolicyAction.APPROVAL, "approval_pending")])
def test_every_policy_action_maps_to_outcome(action, outcome):
    real = evaluate_composed(_ctx(), sources=[_Src("rule", action, "r")])
    assert decision_from_policy(real, WS).outcome == outcome


def test_policy_consistency_enum_values_pinned():
    assert {a.value for a in PolicyAction} == {"ALLOW", "WARN", "APPROVAL", "BLOCK"}


def test_approval_fixture_validates_and_rejects_leaky_fields():
    ApprovalRef.model_validate(_load("approval_valid.json"))
    leaky = _load("approval_valid.json")
    leaky["tool_input"] = {"command": "x"}
    with pytest.raises(ValidationError):
        ApprovalRef.model_validate(leaky)


def test_entities_refuse_unknown_fields_and_hide_inputs():
    for model in ENTITY_MODELS.values():
        assert model.model_config["extra"] == "forbid"
    with pytest.raises(ValidationError) as e:
        ENTITY_MODELS["McpServer"].model_validate(
            {"id": str(uuid4()), "workspace_id": str(WS), "name": "n", "encrypted_auth": "TOPSECRET"})
    assert "TOPSECRET" not in str(e.value)


def test_mcp_server_ref_excludes_url_and_auth_fields():
    assert not {"url", "encrypted_auth"} & set(ENTITY_MODELS["McpServer"].model_fields)


def test_endpoint_is_authenticated_and_permission_gated():
    from app.contracts.router import router
    route = next(r for r in router.routes if r.path == "/api/v1/contracts")
    perms = {getattr(d.call, "__conduct_permission__", None) for d in route.dependant.dependencies}
    assert "guard.policies.view" in perms
    names = {getattr(d.call, "__name__", "") for d in route.dependant.dependencies}
    assert "get_workspace_id" in names


def test_endpoint_serves_catalogue():
    from app.core import auth
    from app.main import app
    app.dependency_overrides[auth.get_workspace_id] = lambda: str(WS)
    try:
        r = TestClient(app).get("/api/v1/contracts")
    finally:
        app.dependency_overrides.pop(auth.get_workspace_id, None)
    assert r.status_code == 200 and "Decision" in r.json()["entities"]


def test_endpoint_denies_unauthenticated():
    from app.main import app
    r = TestClient(app).get("/api/v1/contracts")
    assert r.status_code in (401, 403)
