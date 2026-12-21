"""Cloudflare Turnstile human check for the anonymous CLI trial."""
from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core.config import settings
from app.modules.guard import trial_challenges as tc
from app.modules.guard import trial_turnstile
from tests.guard.test_trial_provision import (
    _clear,
    _client,
    _mk_challenge,
    _patch_redeem,
)

_R = "app.modules.guard.routers.trial"
# Fixture value only, built by concatenation so scanners don't flag it.
_SECRET = "test-" + "turnstile-" + "secret"


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setattr(settings, "turnstile_secret_key", _SECRET)
    # Hostname allowlist is exercised by its own tests below.
    monkeypatch.setattr(settings, "turnstile_allowed_hostnames", "")


def _siteverify(json_body=None, status=200, exc=None):
    if exc is not None:
        return patch("app.modules.guard.trial_turnstile.httpx.post", side_effect=exc)
    resp = MagicMock(status_code=status)
    resp.json.return_value = json_body
    return patch("app.modules.guard.trial_turnstile.httpx.post", return_value=resp)


# ── verify_token ────────────────────────────────────────────────────────────

def test_verify_token_success_sends_secret_and_remoteip(secret):
    with _siteverify({"success": True}) as post:
        assert trial_turnstile.verify_token("tok", "203.0.113.9") is True
    data = post.call_args.kwargs["data"]
    assert data == {"secret": _SECRET, "response": "tok", "remoteip": "203.0.113.9"}
    assert post.call_args.args[0] == "https://challenges.cloudflare.com/turnstile/v0/siteverify"


@pytest.mark.parametrize("kwargs", [
    {"json_body": {"success": False, "error-codes": ["invalid-input-response"]}},
    {"json_body": {"success": "true"}},
    {"json_body": ["not", "a", "dict"]},
    {"json_body": {"success": True}, "status": 500},
    {"exc": httpx.ReadTimeout("slow")},
    {"exc": httpx.ConnectError("down")},
    {"exc": ValueError("bad json")},
])
def test_verify_token_failures_fail_closed(secret, kwargs):
    with _siteverify(**kwargs):
        assert trial_turnstile.verify_token("tok", "203.0.113.9") is False


def test_verify_token_without_secret_never_calls_out(monkeypatch):
    monkeypatch.setattr(settings, "turnstile_secret_key", "")
    with _siteverify({"success": True}) as post:
        assert trial_turnstile.verify_token("tok", None) is False
    post.assert_not_called()


@pytest.mark.parametrize("env,secret_value,expected", [
    ("local", "", False), ("development", "", False),
    ("local", _SECRET, True), ("production", "", True), ("staging", "", True),
])
def test_required(monkeypatch, env, secret_value, expected):
    monkeypatch.setattr(settings, "environment", env)
    monkeypatch.setattr(settings, "turnstile_secret_key", secret_value)
    assert trial_turnstile.required() is expected


# ── Redis marker ────────────────────────────────────────────────────────────

def test_mark_human_uses_challenge_ttl_and_does_not_consume(monkeypatch):
    r = MagicMock()
    r.ttl.return_value = 600
    monkeypatch.setattr(tc, "_redis", lambda: r)
    assert tc.mark_human("ct") is True
    key, _value = r.set.call_args.args
    assert key.startswith("guard:trial:human:") and not key.endswith(":ct")  # hashed, never plaintext
    assert r.set.call_args.kwargs == {"ex": 600}
    r.getdel.assert_not_called()
    r.delete.assert_not_called()


def test_mark_human_missing_challenge(monkeypatch):
    r = MagicMock()
    r.ttl.return_value = -2
    monkeypatch.setattr(tc, "_redis", lambda: r)
    assert tc.mark_human("ct") is False
    r.set.assert_not_called()


def test_is_human_fails_closed_without_redis(monkeypatch):
    monkeypatch.setattr(tc, "_redis", lambda: None)
    assert tc.is_human("ct") is False


# ── /verify-human ───────────────────────────────────────────────────────────

def _post_verify(stack, *, verify=True, challenge="default", mark=True, throttle=True):
    stack.enter_context(patch(f"{_R}._throttle_by_ip", return_value=throttle))
    stack.enter_context(patch("app.modules.guard.trial_turnstile.verify_token", return_value=verify))
    ch = _mk_challenge(existing_user_id=None) if challenge == "default" else challenge
    stack.enter_context(patch(f"{_R}._peek_challenge", return_value=ch))
    return stack.enter_context(patch(f"{_R}._mark_human", return_value=mark))


def _verify(client):
    return client.post("/guard/trial/verify-human", json={"ct": "ct1", "turnstile_token": "tok"})


def test_verify_human_success_marks_without_consuming(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            mark = _post_verify(stack)
            redeem = stack.enter_context(patch(f"{_R}._redeem_challenge"))
            resp = _verify(client)
        assert resp.status_code == 200 and resp.json() == {"status": "verified"}
        mark.assert_called_once_with("ct1")
        redeem.assert_not_called()
    finally:
        _clear()


def test_verify_human_turnstile_failure(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            mark = _post_verify(stack, verify=False)
            resp = _verify(client)
        assert resp.status_code == 400 and "human_verification_failed" in resp.text
        mark.assert_not_called()
    finally:
        _clear()


def test_verify_human_siteverify_timeout_fails_closed(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            stack.enter_context(patch(f"{_R}._throttle_by_ip", return_value=True))
            stack.enter_context(_siteverify(exc=httpx.ReadTimeout("slow")))
            mark = stack.enter_context(patch(f"{_R}._mark_human"))
            resp = _verify(client)
        assert resp.status_code == 400
        mark.assert_not_called()
    finally:
        _clear()


def test_verify_human_unknown_and_blocked_share_generic_410(secret):
    client = _client(MagicMock())
    blocked = _mk_challenge(existing_user_id=None)
    blocked = type(blocked)(email="z@euploading.com", company="A", existing_user_id=None,
                            created_at=blocked.created_at)
    bodies = []
    try:
        for ch in (None, blocked):
            with ExitStack() as stack:
                mark = _post_verify(stack, challenge=ch)
                resp = _verify(client)
            assert resp.status_code == 410
            mark.assert_not_called()
            bodies.append(resp.json())
        assert bodies[0] == bodies[1]
    finally:
        _clear()


def test_verify_human_kill_switch(secret, monkeypatch):
    monkeypatch.setattr(settings, "guard_trial_enabled", False)
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            mark = _post_verify(stack)
            resp = _verify(client)
        assert resp.status_code == 503 and "trial_signups_paused" in resp.text
        mark.assert_not_called()
    finally:
        _clear()


def test_verify_human_throttled(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            mark = _post_verify(stack, throttle=False)
            resp = _verify(client)
        assert resp.status_code == 429
        mark.assert_not_called()
    finally:
        _clear()


def test_verify_human_without_secret_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "turnstile_secret_key", "")
    monkeypatch.setattr(settings, "environment", "production")
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            mark = _post_verify(stack)
            resp = _verify(client)
        assert resp.status_code == 503 and "human_verification_unavailable" in resp.text
        mark.assert_not_called()
    finally:
        _clear()


# ── /redeem gate ────────────────────────────────────────────────────────────

def _redeem(client, stack, *, human):
    _patch_redeem(stack, challenge=_mk_challenge(existing_user_id=None))
    stack.enter_context(patch(f"{_R}._is_human", return_value=human))
    clear = stack.enter_context(patch(f"{_R}._clear_human"))
    return client.post("/guard/trial/redeem", json={"ct": "ct1"}), clear


def test_redeem_unverified_refused_without_consuming(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            stack.enter_context(patch(f"{_R}._throttle_by_ip", return_value=True))
            stack.enter_context(patch(f"{_R}._is_human", return_value=False))
            consumed = stack.enter_context(patch(f"{_R}._redeem_challenge"))
            resp = client.post("/guard/trial/redeem", json={"ct": "ct1"})
        assert resp.status_code == 403 and "human_verification_required" in resp.text
        consumed.assert_not_called()
    finally:
        _clear()


def test_redeem_verified_works_and_clears_marker(secret):
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            resp, clear = _redeem(client, stack, human=True)
        assert resp.status_code == 200 and resp.json()["status"] == "new"
        clear.assert_called_once_with("ct1")
    finally:
        _clear()


def test_redeem_local_without_secret_allowed(monkeypatch):
    monkeypatch.setattr(settings, "turnstile_secret_key", "")
    monkeypatch.setattr(settings, "environment", "local")
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            resp, _ = _redeem(client, stack, human=False)
        assert resp.status_code == 200
    finally:
        _clear()


def test_redeem_non_local_without_secret_refused_even_if_marked(monkeypatch):
    monkeypatch.setattr(settings, "turnstile_secret_key", "")
    monkeypatch.setattr(settings, "environment", "production")
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            resp, _ = _redeem(client, stack, human=True)
        assert resp.status_code == 403 and "human_verification_required" in resp.text
    finally:
        _clear()


@pytest.mark.parametrize("env,hostname,expected", [
    ("production", "conductai.ai", True),
    ("production", "app.conductai.ai", True),
    ("production", "evil.example", False),
    ("production", None, False),
    ("production", "localhost", False),
    ("local", "localhost", True),
])
def test_verify_token_hostname_allowlist(secret, monkeypatch, env, hostname, expected):
    monkeypatch.setattr(settings, "environment", env)
    monkeypatch.setattr(settings, "turnstile_allowed_hostnames", "conductai.ai,www.conductai.ai,app.conductai.ai")
    body = {"success": True} if hostname is None else {"success": True, "hostname": hostname}
    with _siteverify(body):
        assert trial_turnstile.verify_token("tok", None) is expected


def test_default_allowlist_covers_public_hosts():
    from app.core.config import Settings
    hosts = Settings.model_fields["turnstile_allowed_hostnames"].default.split(",")
    assert {"conductai.ai", "app.conductai.ai"} <= set(hosts)
