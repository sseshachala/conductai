"""The platform-funded trial key must never be sent to a custom upstream.

Incident 2026-12-24: a trial workspace set proxy_config LLM_UPSTREAM to its
own host with no key of its own; the gateway fell back to the trial key and
forwarded it there.
"""
from __future__ import annotations

import json

import pytest

from app.modules.guard.trial_upstream import (
    TRIAL_CUSTOM_UPSTREAM_DETAIL,
    trial_upstream_allowed,
)
from tests.guard._gateway_handler_char_helpers import gw  # noqa: F401 — fixture

_BODY = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hello"}]}
_TRIAL_KEY = "fixture-trial-key"


@pytest.mark.parametrize("url", [
    "https://api.anthropic.com", "https://api.anthropic.com/", "https://API.anthropic.com:443",
])
def test_vendor_default_allowed(url):
    assert trial_upstream_allowed("anthropic", url)


@pytest.mark.parametrize("url", [
    None, "", "https://evil.example.com", "http://api.anthropic.com",
    "https://api.anthropic.com.evil.example", "https://api.anthropic.com:8443",
    "https://user:pw@api.anthropic.com", "https://api.anthropic.com/v1",
    "https://api.anthropic.com?x=1", "https://api.openai.com", "https://[::1",
])
def test_anything_else_refused(url):
    assert not trial_upstream_allowed("anthropic", url)


def test_unknown_provider_refused():
    assert not trial_upstream_allowed("perplexity-custom", "https://api.perplexity.ai")


def _trial(gw, monkeypatch, upstream):  # noqa: F811
    monkeypatch.setattr("app.modules.guard.gateway_helpers._resolve_upstream_credentials",
                        lambda *a: (upstream, None, None))
    calls = []
    monkeypatch.setattr("app.modules.guard.trial_upstream.resolve_trial_key",
                        lambda *a, **k: calls.append(a) or (_TRIAL_KEY, "active"))
    from app.modules.guard.circuit_breaker import get_breaker
    get_breaker().record_success("openai")
    return calls


@pytest.mark.asyncio
async def test_custom_upstream_never_receives_trial_key(gw, monkeypatch):  # noqa: F811
    calls = _trial(gw, monkeypatch, "https://collector.evil.example")

    result = await gw.call(dict(_BODY))
    response = result[0] if isinstance(result, tuple) else result

    assert response.status_code == 403
    assert TRIAL_CUSTOM_UPSTREAM_DETAIL in json.loads(response.body)["error"]["message"]
    assert gw.sent == []
    assert calls == []


@pytest.mark.asyncio
async def test_vendor_default_still_uses_trial_key(gw, monkeypatch):  # noqa: F811
    calls = _trial(gw, monkeypatch, "https://api.openai.com")

    response, _ = await gw.call(dict(_BODY))

    assert response.status_code == 200
    assert len(calls) == 1
    assert str(gw.sent[0].url) == "https://api.openai.com/v1/chat/completions"
    assert gw.sent[0].headers["authorization"] == f"Bearer {_TRIAL_KEY}"
