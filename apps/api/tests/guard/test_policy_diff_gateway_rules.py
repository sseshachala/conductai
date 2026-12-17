"""The publish review shows every rule the gateway enforces, including custom
prompt/response rules stored under the gateway's evaluation persona (proxy)."""
from datetime import datetime, timezone

from app.modules.guard.policy_versions import diff_inputs, persona_view

EMPTY = {"packs": [], "pack_rules": [], "custom_rules": [], "overrides": []}
RESPONSE_RULE = {
    "rule_id": "canary-response",
    "persona": "proxy",  # what POST /guard/policies stores for gates=["response"]
    "body": {"action": "block", "match_pattern": "CANARY", "gates": ["response"],
             "persona_affinity": ["agent", "gateway", "proxy"]},
}


def _with(*customs):
    return {**EMPTY, "custom_rules": list(customs)}


def test_adding_a_gateway_response_rule_appears_in_the_review_diff():
    diff = diff_inputs(EMPTY, _with(RESPONSE_RULE), include_values=True)
    assert [(e["rule_id"], e["personas"]) for e in diff["added"]] == [("canary-response", ["gateway"])]
    assert diff["counts"] == {"added": 1, "removed": 0, "changed": 0}


def test_removing_it_appears_too():
    diff = diff_inputs(_with(RESPONSE_RULE), EMPTY, include_values=False)
    assert [e["rule_id"] for e in diff["removed"]] == ["canary-response"]


def test_changing_its_pattern_appears_with_values():
    changed = {**RESPONSE_RULE, "body": {**RESPONSE_RULE["body"], "match_pattern": "OTHER"}}
    diff = diff_inputs(_with(RESPONSE_RULE), _with(changed), include_values=True)
    [entry] = diff["changed"]
    assert entry["rule_id"] == "canary-response" and "match_pattern" in entry["fields"]
    assert entry["after"]["match_pattern"] == "OTHER"


def test_agent_column_does_not_pick_up_gateway_rules():
    now = datetime.now(timezone.utc)
    assert [r["id"] for r in persona_view(_with(RESPONSE_RULE), "gateway", now)] == ["canary-response"]
    assert persona_view(_with(RESPONSE_RULE), "agent", now) == []
