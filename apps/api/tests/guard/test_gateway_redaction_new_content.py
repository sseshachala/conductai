"""Gateway credential redaction and new-content-only block evaluation.

Fixture secrets are assembled at runtime so no scanner flags this file.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.guard import new_content, policy, redaction
from app.guard.policy import flatten_prompt
from app.guard.policy_types import PolicyAction, PolicyContext
from app.guard.sources import RulePolicySource

PACK = Path(__file__).parents[2] / "app/modules/guard/skill_packs/conduct-base.json"
AWS = "AKIA" + "IOSFODNN7EXAMPLE"
PG = "postgres" + "://app_user:" + "s3cretPw99" + "@db.internal:5432/prod"
GH = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
ENV = "DATABASE" + "_URL=" + "fake_value_123456"
MARK = "ZZ-NEW-TURN-MARK"
WS = "00000000-0000-0000-0000-000000000001"


def _cred_rule() -> dict:
    data = json.loads(PACK.read_text())
    return next(r for r in data["rules"] if r["id"] == "proxy-no-credential-leak")


def _block_rule(**kw) -> dict:
    return {"id": "mark-block", "persona": "proxy", "match_pattern": MARK, "action": "block", **kw}


@pytest.fixture
def snapshot(monkeypatch):
    rules: list[dict] = []
    monkeypatch.setattr(policy, "SessionLocal", lambda: MagicMock())
    monkeypatch.setattr(policy, "_canonical_workspace_id", lambda w: w)
    monkeypatch.setattr(policy, "set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(policy, "compute_policy", lambda db, w, s: rules)
    policy.reset_seen_tool_hits()
    return rules


def _run(body, new_body=None):
    ctx = PolicyContext(workspace_id=WS, provider="anthropic", model="m", body=body,
                        gate="prompt", new_content_body=new_body)
    from app.guard.policy import evaluate_composed
    return evaluate_composed(ctx, sources=[RulePolicySource()]), ctx


def test_pack_rule_is_redact_and_versioned():
    assert redaction.is_redact_rule(_cred_rule())
    assert json.loads(PACK.read_text())["version"] == "2.21.0"


# ── redaction ────────────────────────────────────────────────────────────────

def test_redacts_all_shapes_deterministically_without_mutating_input():
    body = {
        "system": f"deploy with {AWS}",
        "messages": [
            {"role": "user", "content": f"conn {PG} and {ENV}"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "bash",
                                                 "input": {"command": f"echo {GH}"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                           "content": [{"type": "text", "text": f"out {AWS}"}]}]},
            {"role": "tool", "tool_call_id": "c", "content": f"openai tool {GH}"},
        ],
        "input": [{"role": "user", "content": [{"type": "input_text", "text": PG}]}],
    }
    original = copy.deepcopy(body)
    first = redaction.redact_body(body, [_cred_rule()])
    second = redaction.redact_body(copy.deepcopy(body), [_cred_rule()])
    assert body == original
    assert first.body == second.body  # deterministic -> stable prompt caching
    dumped = json.dumps(first.body)
    for secret in (AWS, PG, GH, "fake_value_123456", "s3cretPw99"):
        assert secret not in dumped
    assert "[REDACTED:aws_access_key]" in dumped and "[REDACTED:postgres_url]" in dumped
    assert "[REDACTED:github_token]" in dumped and "[REDACTED:env_assignment]" in dumped
    assert first.body["messages"][1]["content"][0]["input"]["command"] == "echo [REDACTED:github_token]"
    assert first.body["messages"][1]["content"][0]["id"] == "t1"  # identifiers untouched
    assert first.counts == {"proxy-no-credential-leak": {
        "aws_access_key": 2, "postgres_url": 2, "env_assignment": 1, "github_token": 2}}
    assert "s3cretPw99" not in json.dumps(first.counts)


def test_clean_body_is_returned_unchanged():
    body = {"messages": [{"role": "user", "content": "hello"}]}
    result = redaction.redact_body(body, [_cred_rule()])
    assert result.body is body and result.total == 0


def test_placeholder_values_are_not_redacted():
    body = {"messages": [{"role": "user", "content": "DATABASE_URL=changeme_please"}]}
    assert redaction.redact_body(body, [_cred_rule()]).total == 0


def test_evaluate_forwards_with_redaction_and_decision_has_no_secret(snapshot):
    snapshot.append(_cred_rule())
    body = {"messages": [{"role": "user", "content": f"key {AWS}"}]}
    decision, ctx = _run(body)
    assert decision.action == PolicyAction.ALLOW and not decision.blocks
    result = ctx.extras["redaction"]
    assert result.counts == {"proxy-no-credential-leak": {"aws_access_key": 1}}
    assert AWS not in json.dumps(decision.extras["raw"], default=str)
    assert "redaction" not in decision.extras["raw"]


def test_overridden_to_warn_rule_does_not_redact_and_still_matches(snapshot):
    rule = {**_cred_rule(), "action": "warn"}
    snapshot.append(rule)
    decision, ctx = _run({"messages": [{"role": "user", "content": AWS}]})
    assert decision.action == PolicyAction.WARN and "redaction" not in ctx.extras


# ── new-content-only block evaluation ────────────────────────────────────────

HISTORY_ANTHROPIC = {
    "system": MARK,
    "messages": [
        {"role": "user", "content": f"old turn {MARK}"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "benign follow-up"},
    ],
}


def test_new_content_anthropic_is_final_turn_only():
    nb = new_content.new_content_body(HISTORY_ANTHROPIC)
    assert "system" not in nb and flatten_prompt(nb) == "benign follow-up"


def test_new_content_openai_includes_trailing_tool_and_user_messages():
    body = {"messages": [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c"}]},
        {"role": "tool", "tool_call_id": "c", "content": "tool out"},
        {"role": "user", "content": "now"},
    ]}
    msgs = new_content.new_content_body(body)["messages"]
    assert [m["role"] for m in msgs] == ["tool", "user"]


def test_new_content_responses_api_items():
    body = {"instructions": MARK, "input": [
        {"role": "user", "content": "old"}, {"type": "function_call", "name": "f"},
        {"type": "function_call_output", "call_id": "c", "output": "o"}, {"role": "user", "content": "new"}]}
    nb = new_content.new_content_body(body)
    assert "instructions" not in nb and len(nb["input"]) == 2


@pytest.mark.parametrize("shape", ["anthropic", "openai"])
def test_old_match_with_benign_new_turn_is_not_blocked(snapshot, shape):
    snapshot.append(_block_rule())
    body = HISTORY_ANTHROPIC if shape == "anthropic" else {"messages": HISTORY_ANTHROPIC["messages"]}
    decision, _ = _run(body, new_content.new_content_body(body))
    assert decision.action == PolicyAction.ALLOW


def test_block_rule_matching_new_turn_blocks(snapshot):
    snapshot.append(_block_rule())
    body = {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"},
                         {"role": "user", "content": f"fresh {MARK}"}]}
    decision, _ = _run(body, new_content.new_content_body(body))
    assert decision.action == PolicyAction.BLOCK


def test_first_request_scans_whole_body(snapshot):
    snapshot.append(_block_rule())
    decision, _ = _run(HISTORY_ANTHROPIC, None)  # None = first request of session
    assert decision.action == PolicyAction.BLOCK


def test_warn_rules_keep_whole_body_scan(snapshot):
    snapshot.append(_block_rule(action="warn"))
    decision, _ = _run(HISTORY_ANTHROPIC, new_content.new_content_body(HISTORY_ANTHROPIC))
    assert decision.action == PolicyAction.WARN


def test_tool_result_block_rule_only_sees_new_tool_results(snapshot):
    snapshot.append(_block_rule(match_content_source=["tool_result"]))
    old = {"messages": [
        {"role": "tool", "tool_call_id": "c", "content": MARK},
        {"role": "assistant", "content": "seen"},
        {"role": "user", "content": "next"}]}
    assert _run(old, new_content.new_content_body(old))[0].action == PolicyAction.ALLOW
    assert _run(old, None)[0].action == PolicyAction.BLOCK


# ── session history lookup ───────────────────────────────────────────────────

def test_no_session_id_means_no_prior_history():
    assert new_content.session_has_prior_gateway_request(MagicMock(), WS, None) is False


def test_prior_row_found_and_missing():
    new_content.reset_seen_sessions()
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    assert new_content.session_has_prior_gateway_request(db, WS, "sess") is False
    db.query.return_value.filter.return_value.first.return_value = (1,)
    assert new_content.session_has_prior_gateway_request(db, WS, "sess") is True
    new_content.reset_seen_sessions()


# ── gateway phase: forwarded body, audit, logs ───────────────────────────────

def test_apply_redaction_sets_audit_and_never_logs_secret(capsys):
    from app.modules.guard import gateway_phase_policy as phase
    st = MagicMock(body={"messages": []}, routing_meta=None, workspace_id=WS)
    result = redaction.redact_body({"messages": [{"role": "user", "content": f"k {AWS}"}]}, [_cred_rule()])
    phase._apply_redaction(st, result, warned=False)
    assert st.audit_decision == "redacted" and st.audit_rule_id == "proxy-no-credential-leak"
    assert st.routing_meta["redaction"] == {"proxy-no-credential-leak": {"aws_access_key": 1}}
    assert AWS not in st.prompt_summary and AWS not in json.dumps(st.body)
    out = capsys.readouterr()
    assert AWS not in out.out + out.err


def test_response_gate_and_streaming_are_not_redacted(snapshot):
    snapshot.append(_cred_rule())
    ctx = PolicyContext(workspace_id=WS, provider="anthropic", model="m", gate="response",
                        body={"choices": [{"message": {"content": AWS}}]})
    from app.guard.policy import evaluate_composed
    evaluate_composed(ctx, sources=[RulePolicySource()])
    assert "redaction" not in ctx.extras


@pytest.mark.asyncio
async def test_prompt_gate_end_to_end_forwards_redacted_body(snapshot, monkeypatch):
    """History holds a credential; the request is forwarded redacted, audited, not blocked."""
    from fastapi import BackgroundTasks
    from app.modules.guard import gateway_phase_policy as phase
    snapshot.append(_cred_rule())
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock())
    monkeypatch.setattr("app.core.workspace_context.set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(new_content, "session_has_prior_gateway_request", lambda *a, **k: True)
    body = {"messages": [
        {"role": "user", "content": f"use {PG}"}, {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "continue"}]}
    st = MagicMock(body=body, routing_meta=None, workspace_id=WS, clerk_user_id="u", provider="anthropic",
                   model="m", ai_tool="claude-code", agent_identity_id=None, agent_risk_tier=None,
                   tools_offered=[], tool_names_supplied=[], hook_session_id="sess",
                   background=BackgroundTasks())
    assert await phase.evaluate_prompt_gate(st) is None
    assert PG not in json.dumps(st.body) and "[REDACTED:postgres_url]" in json.dumps(st.body)
    assert st.audit_decision == "redacted"
    assert st.routing_meta["redaction"]["proxy-no-credential-leak"] == {"postgres_url": 1}
    assert "s3cretPw99" not in json.dumps(st.routing_meta) + st.prompt_summary


# ── redact rules still block what redaction cannot rewrite (unicode-obfuscated) ──

ZW_AWS = "AK​IA" + "IOSFODNN7EXAMPLE"          # zero-width space inside the prefix
FW_AWS = "AKIA" + "".join(chr(ord(c) + 0xFEE0) for c in "IOSFODNN7EXAMPLE")  # fullwidth


@pytest.mark.parametrize("secret", [ZW_AWS, FW_AWS])
def test_obfuscated_credential_in_new_turn_blocks(snapshot, secret):
    snapshot.append(_cred_rule())
    body = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                         {"role": "user", "content": f"key {secret}"}]}
    decision, ctx = _run(body, new_content.new_content_body(body))
    assert decision.action == PolicyAction.BLOCK and decision.rule_id == "proxy-no-credential-leak"


def test_obfuscated_credential_in_old_turn_is_forwarded(snapshot):
    snapshot.append(_cred_rule())
    body = {"messages": [{"role": "user", "content": f"key {ZW_AWS}"}, {"role": "assistant", "content": "b"},
                         {"role": "user", "content": "benign"}]}
    decision, _ = _run(body, new_content.new_content_body(body))
    assert decision.action == PolicyAction.ALLOW


def test_obfuscated_credential_on_first_request_blocks(snapshot):
    snapshot.append(_cred_rule())
    body = {"messages": [{"role": "user", "content": f"key {ZW_AWS}"}, {"role": "assistant", "content": "b"},
                         {"role": "user", "content": "benign"}]}
    assert _run(body, None)[0].action == PolicyAction.BLOCK


def test_plain_credential_is_redacted_not_blocked(snapshot):
    snapshot.append(_cred_rule())
    body = {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                         {"role": "user", "content": f"key {AWS}"}]}
    decision, ctx = _run(body, new_content.new_content_body(body))
    assert decision.action == PolicyAction.ALLOW and ctx.extras["redaction"].total == 1
