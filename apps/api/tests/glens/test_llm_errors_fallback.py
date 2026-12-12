"""Lens: client-safe LLM error mapping and governed provider fallback."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.guard.gateway_errors import GuardedLLMBlocked
from app.modules.glens import llm_constants as C
from app.modules.glens import llm_fallback
from app.modules.glens.llm_errors import LensConfigError, LensGuardBlocked, client_safe_error
from app.modules.glens.llm_fallback import LensLLM, LlmConfig
from app.runtime.llm_client import LLMProviderHTTPError, LLMUpstreamError


def _upstream(status: int) -> LLMUpstreamError:
    return LLMUpstreamError(
        provider="openai", status=status, content_type="text/html",
        body_snippet="<html>blocked</html>", cf_ray="9abc123def-IAD", request_id="req-SECRET-1", attempts=3,
    )


def _assert_safe(msg: str) -> None:
    for leak in ("cf_ray", "9abc123def", "render_req", "req-SECRET", "LLMUpstreamError", "Exception", "upstream blocked"):
        assert leak not in msg


@pytest.mark.parametrize("exc,cat,expected", [
    (_upstream(429), C.CAT_RATE_LIMIT, C.MSG_RATE_LIMIT),
    (LLMProviderHTTPError("OpenAI 401: bad key sk-xyz", provider="openai", status=401), C.CAT_AUTH, C.MSG_AUTH),
    (LLMProviderHTTPError("OpenAI 403: nope", provider="openai", status=403), C.CAT_AUTH, C.MSG_AUTH),
    (_upstream(503), C.CAT_UNAVAILABLE, C.MSG_UNAVAILABLE),
    (_upstream(0), C.CAT_UNAVAILABLE, C.MSG_UNAVAILABLE),
    (TimeoutError("read timed out host=internal"), C.CAT_UNAVAILABLE, C.MSG_UNAVAILABLE),
])
def test_known_errors_map_to_safe_messages(exc, cat, expected):
    info = client_safe_error(exc)
    assert info.category == cat
    assert info.user_message == expected
    _assert_safe(info.user_message)


def test_upstream_waf_403_is_unavailable_not_auth():
    assert client_safe_error(_upstream(403)).category == C.CAT_UNAVAILABLE


def test_config_error_passes_its_own_message():
    info = client_safe_error(LensConfigError("Lens has no openai API key. Add it."))
    assert info.category == C.CAT_CONFIG
    assert info.user_message == "Lens has no openai API key. Add it."


def test_plain_valueerror_is_not_passed_through():
    info = client_safe_error(ValueError("internal detail postgres://u:p@h/db"))
    assert info.category == C.CAT_UNKNOWN
    assert "postgres" not in info.user_message


def test_guard_blocks_keep_policy_message():
    assert "no-env-read" in client_safe_error(LensGuardBlocked("Guard blocked Lens call: no-env-read")).user_message
    blk = GuardedLLMBlocked(status=403, detail="rule no-env-read", payload={})
    msg = client_safe_error(blk).user_message
    assert msg == "Guard blocked Lens call: rule no-env-read"
    assert "GuardedLLMBlocked" not in msg


def test_unknown_gets_generic_with_reference():
    info = client_safe_error(RuntimeError("secret internals cf_ray=abc"))
    assert info.category == C.CAT_UNKNOWN and info.reference
    assert info.user_message == C.MSG_UNKNOWN.format(ref=info.reference)
    assert "RuntimeError" not in info.user_message and "secret" not in info.user_message
    _assert_safe(info.user_message)


# ── fallback ────────────────────────────────────────────────────────────────

@pytest.fixture
def fb(monkeypatch):
    """Executor with openai primary; anthropic has tier model + key."""
    ex = SimpleNamespace(db=object(), workspace_id="ws", llm_fallback=None)
    tier_map = {"openai": {"balanced": "gpt-4.1-mini"}, "anthropic": {"balanced": "claude-sonnet-4-6"}}
    monkeypatch.setattr("app.runtime.model_router._load_primitives", lambda db, ws: ("openai", tier_map))
    keys = {"anthropic": "test-only"}

    def _key(executor, provider):
        if provider not in keys:
            raise LensConfigError("no key")
        return keys[provider]

    monkeypatch.setattr(llm_fallback, "load_provider_key", _key)
    monkeypatch.setattr("app.runtime.llm_client.client_for", lambda p, api_key=None: f"client-{p}")
    return ex, keys, LensLLM(ex, LlmConfig("client-openai", "openai", "gpt-4.1-mini"))


def test_primary_429_falls_back_and_records_metadata(fb):
    ex, _, llm = fb
    calls = []

    def fn(cfg):
        calls.append(cfg.provider)
        if cfg.provider == "openai":
            raise _upstream(429)
        return "ok"

    assert llm.run(fn) == "ok"
    assert calls == ["openai", "anthropic"]
    assert ex.llm_fallback == {"from": "openai", "to": "anthropic", "category": C.CAT_RATE_LIMIT}
    assert llm.cfg.model == "claude-sonnet-4-6"


def test_no_fallback_key_raises_original_safe_429(fb):
    ex, keys, llm = fb
    keys.clear()

    def fn(cfg):
        raise _upstream(429)

    with pytest.raises(LLMUpstreamError) as ei:
        llm.run(fn)
    assert client_safe_error(ei.value).user_message == C.MSG_RATE_LIMIT
    assert ex.llm_fallback is None


def test_no_fallback_after_partial_output(fb):
    _, _, llm = fb
    emitted = {"v": False}
    calls = []

    def fn(cfg):
        calls.append(cfg.provider)
        emitted["v"] = True
        raise _upstream(429)

    with pytest.raises(LLMUpstreamError):
        llm.run(fn, can_fallback=lambda: not emitted["v"])
    assert calls == ["openai"]


def test_fallback_call_still_subject_to_policy_block(fb):
    _, _, llm = fb
    calls = []

    def fn(cfg):
        calls.append(cfg.provider)
        if cfg.provider == "openai":
            raise _upstream(429)
        raise GuardedLLMBlocked(status=403, detail="blocked by rule x", payload={})

    with pytest.raises(GuardedLLMBlocked):
        llm.run(fn)
    assert calls == ["openai", "anthropic"]


def test_policy_block_on_primary_does_not_fall_back(fb):
    _, _, llm = fb
    calls = []

    def fn(cfg):
        calls.append(cfg.provider)
        raise GuardedLLMBlocked(status=403, detail="x", payload={})

    with pytest.raises(GuardedLLMBlocked):
        llm.run(fn)
    assert calls == ["openai"]


def test_each_provider_tried_at_most_once(fb):
    _, _, llm = fb
    calls = []

    def fn(cfg):
        calls.append(cfg.provider)
        raise _upstream(503)

    with pytest.raises(LLMUpstreamError):
        llm.run(fn)
    assert calls == ["openai", "anthropic"]


def test_unknown_error_does_not_fall_back(fb):
    _, _, llm = fb
    with pytest.raises(RuntimeError):
        llm.run(MagicMock(side_effect=RuntimeError("boom")))


def test_resolve_tools_uses_fallback_provider_for_hello(monkeypatch):
    from app.modules.glens.routers import chat
    from app.runtime.llm_client import LLMTextBlock

    ex = SimpleNamespace(db=object(), workspace_id="ws", llm_fallback=None, lens_llm=None,
                         entry_query=None, evidence_query=None, evidence_tool=None, clerk_user_id="u")
    monkeypatch.setattr(chat, "_llm_config", lambda _: ("client-openai", "openai", "gpt-4.1-mini"))
    monkeypatch.setattr(
        llm_fallback, "next_fallback",
        lambda executor, tried: LlmConfig("client-anthropic", "anthropic", "claude-sonnet-4-6"),
    )
    seen = []

    def completion(_ex, provider, model, client, **kw):
        seen.append((provider, client))
        if provider == "openai":
            raise _upstream(429)
        return SimpleNamespace(content=[LLMTextBlock(text="Hi!")])

    monkeypatch.setattr(chat, "_guarded_openai_completion", completion)
    _, text, calls = chat._resolve_tools([{"role": "user", "content": "hello"}], "sys", ex)
    assert text == "Hi!" and calls == []
    assert seen == [("openai", "client-openai"), ("anthropic", "client-anthropic")]
    assert ex.llm_fallback["to"] == "anthropic"
