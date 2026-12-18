"""Per-target policy re-check (X1) must evaluate the same content as ingress.

Drives the real ``evaluate_prompt_gate`` (ingress), ``v2_dispatch_inputs`` and
``_build_policy_check``. Fixture secrets are assembled at runtime.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.guard import new_content, policy
from app.guard.sources import RulePolicySource
from app.modules.guard import gateway_phase_dispatch as dispatch
from app.modules.guard import gateway_phase_policy as phase_policy
from app.modules.guard.gateway_request_state import GatewayCall
from app.runtime.attempt_coordinator import PolicyBlock

PACK = Path(__file__).parents[2] / "app/modules/guard/skill_packs/conduct-base.json"
AWS = "AKIA" + "IOSFODNN7EXAMPLE"
MARK = "ZZ-NEW-TURN-MARK"
WS = "00000000-0000-0000-0000-000000000001"
BLOCKED_SENTINEL = object()


def _cred_rule(**kw) -> dict:
    rule = next(r for r in json.loads(PACK.read_text())["rules"] if r["id"] == "proxy-no-credential-leak")
    return {**rule, **kw}


def _block_rule(**kw) -> dict:
    return {"id": "mark-block", "persona": "proxy", "match_pattern": MARK, "action": "block", **kw}


def _model_rule() -> dict:
    return {"id": "model-block", "persona": "proxy", "match_model": "^gpt-4o$", "action": "block"}


def _body(old: str = "old turn", new: str = "benign follow-up") -> dict:
    return {"messages": [
        {"role": "user", "content": old},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": new},
    ]}


@pytest.fixture
def env(monkeypatch):
    rules: list[dict] = []
    state = SimpleNamespace(rules=rules, prior_session=True)
    fake_db = MagicMock()
    monkeypatch.setattr(policy, "SessionLocal", lambda: MagicMock())
    monkeypatch.setattr(policy, "_canonical_workspace_id", lambda w: w)
    monkeypatch.setattr(policy, "set_workspace_rls", lambda db, w: None)
    monkeypatch.setattr(policy, "compute_policy", lambda db, w, s: rules)
    policy.reset_seen_tool_hits()
    real_eval = policy.evaluate_composed
    monkeypatch.setattr(policy, "evaluate_composed",
                        lambda ctx, **kw: real_eval(ctx, sources=[RulePolicySource()]))
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: fake_db)
    monkeypatch.setattr("app.core.workspace_context.set_workspace_rls", lambda *a, **k: None)
    monkeypatch.setattr(new_content, "session_has_prior_gateway_request",
                        lambda db, ws, sid: state.prior_session)
    monkeypatch.setattr("app.modules.guard.routers._proxy_helpers.render_block",
                        lambda *a, **k: BLOCKED_SENTINEL)
    return state


def _call(body: dict, model: str = "cond-alias") -> GatewayCall:
    request = MagicMock()
    request.url.path = "/v1/messages"
    st = GatewayCall(
        request=request, background=MagicMock(), provider="anthropic", upstream_path="/v1/messages",
        auth_header_in="", auth_header_out="", auth_header_fallback=None, bearer=False,
        canonical_profile=True, operation="chat", started=time.monotonic(),
    )
    st.workspace_id, st.body, st.model, st.hook_session_id = WS, body, model, "sess-1"
    return st


def _targets(*models: str) -> list:
    return [SimpleNamespace(provider="anthropic", integration=None, model=m) for m in models]


def _run(st: GatewayCall, *models: str):
    """Ingress, then the per-target check for each target. Returns (ingress, [verdicts])."""
    ingress = asyncio.run(phase_policy.evaluate_prompt_gate(st))
    if ingress is not None:
        return ingress, []
    check, _headers = dispatch.v2_dispatch_inputs(st)
    return None, [asyncio.run(check(t)) for t in _targets(*models)]


def test_old_credential_not_first_request_does_not_block_any_target(env):
    env.rules.append(_cred_rule(redact=False))  # block-only, not redacting
    st = _call(_body(old=f"key {AWS}"))
    ingress, verdicts = _run(st, "claude-a", "claude-b")
    assert ingress is None and verdicts == [None, None]


def test_credential_in_new_turn_blocks_with_non_redact_rule(env):
    env.rules.append(_block_rule())
    st = _call(_body(new=f"please {MARK}"))
    ingress, _ = _run(st)
    assert ingress is BLOCKED_SENTINEL  # ingress already refuses
    # Per-target check on its own sees the same new content and refuses too.
    st.new_content_body = new_content.new_content_body(st.body)
    check, _ = dispatch.v2_dispatch_inputs(st)
    verdict = asyncio.run(check(_targets("claude-a")[0]))
    assert isinstance(verdict, PolicyBlock) and verdict.rule_id == "mark-block"


def test_model_keyed_rule_skips_matching_target_only(env):
    env.rules.append(_model_rule())
    ingress, verdicts = _run(_call(_body()), "gpt-4o", "claude-b")
    assert ingress is None
    assert isinstance(verdicts[0], PolicyBlock) and verdicts[0].rule_id == "model-block"
    assert verdicts[1] is None


def test_first_request_of_session_with_credential_in_history_blocks(env):
    env.prior_session = False
    env.rules.append(_block_rule())
    st = _call(_body(old=f"old {MARK}"))
    ingress, _ = _run(st)
    assert ingress is BLOCKED_SENTINEL
    assert st.new_content_body is None  # first request: whole body, as at ingress
    # And per-target agrees with ingress on a whole-body scan.
    check, _ = dispatch.v2_dispatch_inputs(st)
    assert isinstance(asyncio.run(check(_targets("claude-a")[0])), PolicyBlock)


def test_redact_rule_per_target_sees_redacted_body_and_does_not_block(env):
    env.rules.append(_cred_rule())
    st = _call(_body(new=f"deploy with {AWS}"))
    ingress, verdicts = _run(st, "claude-a", "claude-b")
    assert ingress is None
    assert AWS not in json.dumps(st.body)
    assert AWS not in json.dumps(st.new_content_body)
    assert verdicts == [None, None]


def test_redact_rule_first_request_per_target_does_not_block(env):
    env.prior_session = False
    env.rules.append(_cred_rule())
    st = _call(_body(old=f"old {AWS}"))
    ingress, verdicts = _run(st, "claude-a")
    assert ingress is None and st.new_content_body is None
    assert verdicts == [None]
