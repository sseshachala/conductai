"""#2689: rate-limit and availability refusals use the caller's provider envelope."""
import json

import pytest

from app.modules.guard import gateway_error_constants as EC
from app.modules.guard.gateway_error_shapes import provider_error_response


def _body(r):
    return json.loads(r.body)


def test_anthropic_rate_limit_envelope():
    r = provider_error_response("anthropic_messages", 429, EC.KIND_RATE_LIMIT, "Requests-per-minute limit of 5 reached.",
                                rule_id="rate-limit", retry_after=17)
    assert r.status_code == 429 and r.headers["Retry-After"] == "17" and r.headers["X-Conduct-Rule"] == "rate-limit"
    body = _body(r)
    assert body["type"] == "error" and body["error"]["type"] == "rate_limit_error"
    assert "rate-limit" in body["error"]["message"]


@pytest.mark.parametrize("op", ["openai_chat_completions", "openai_responses"])
def test_openai_rate_limit_envelope(op):
    r = provider_error_response(op, 429, EC.KIND_RATE_LIMIT, "Tokens-per-minute limit of 9 reached.",
                                rule_id="rate-limit", retry_after=3, openai_type="tokens")
    err = _body(r)["error"]
    assert err["type"] == "tokens" and err["code"] == "rate_limit_exceeded" and "rate-limit" in err["message"]
    assert r.headers["Retry-After"] == "3"


def test_outage_shapes_and_unknown_operation_falls_back():
    a = provider_error_response("anthropic_messages", 503, EC.KIND_UNAVAILABLE, "down", retry_after=5)
    assert _body(a)["error"]["type"] == "api_error" and a.status_code == 503
    o = provider_error_response("openai_chat_completions", 503, EC.KIND_UNAVAILABLE, "down")
    assert _body(o)["error"]["code"] == "service_unavailable"
    assert provider_error_response("something_else", 429, EC.KIND_RATE_LIMIT, "x") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("op,metric,check", [
    ("anthropic_messages", "rpm", lambda b: b["error"]["type"] == "rate_limit_error" and b["type"] == "error"),
    ("openai_chat_completions", "tpm", lambda b: b["error"]["type"] == "tokens" and b["error"]["code"] == "rate_limit_exceeded"),
])
async def test_gateway_rate_limit_check_uses_provider_envelope(monkeypatch, op, metric, check):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from uuid import uuid4

    from app.modules.guard import gateway_phase_policy as policy
    from app.modules.guard.gateway_profile_rate_limit import ProfileRateDecision

    decision = ProfileRateDecision(limited=True, reason="limit reached", metric=metric, limit=1,
                                   current=1, scope="profile", retry_after=9)
    monkeypatch.setattr("app.modules.guard.gateway_profile_rate_limit.check_profile_rate_limit",
                        lambda *a, **k: decision)
    monkeypatch.setattr("app.modules.guard.gateway_profile_rate_limit.reserved_profile_tokens", lambda *a: 1)
    monkeypatch.setattr("app.core.database.SessionLocal", MagicMock)
    monkeypatch.setattr(policy, "record_failure", lambda *a, **k: None)
    plan = SimpleNamespace(operation=op, needs_anthropic_conversion=False,
                           resolved=SimpleNamespace(profile_id=uuid4(), revision_id=uuid4()))
    st = SimpleNamespace(workspace_id=str(uuid4()), body={}, v2_plan=plan, agent_identity_id=None,
                         provider="anthropic" if "anthropic" in op else "openai",
                         request=SimpleNamespace(url=SimpleNamespace(path="/v1/x")),
                         canonical_profile=True, profile_rate_admission=None)
    response = await policy.check_rate_limits(st)
    assert response.status_code == 429 and response.headers["Retry-After"] == "9"
    assert check(json.loads(response.body))
