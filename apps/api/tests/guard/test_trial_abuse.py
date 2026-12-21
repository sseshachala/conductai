"""Anonymous-trial abuse controls: kill switch, disposable-domain block, configurable cap."""
from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import settings
from app.modules.guard import trial_abuse
from tests.guard.test_trial_provision import (
    _clear,
    _client,
    _mk_challenge,
    _patch_provision,
    _patch_redeem,
)


@pytest.mark.parametrize("email,blocked", [
    ("x9@euploading.com", True),
    ("a@EUPLOADING.COM", True),
    ("a@mx.euploading.com", True),
    ("a@mailinator.com", True),
    ("a@notmailinator.com", False),
    ("a@example.com", False),
    ("a@conductai.ai", False),
])
def test_domain_blocked(email, blocked):
    assert trial_abuse.domain_blocked(email) is blocked


def test_configured_extra_domains(monkeypatch):
    monkeypatch.setattr(settings, "guard_trial_blocked_email_domains", " Bad.example , @worse.test ")
    assert trial_abuse.domain_blocked("u@bad.example")
    assert trial_abuse.domain_blocked("u@sub.worse.test")
    assert not trial_abuse.domain_blocked("u@good.example")


def test_provision_blocked_domain_same_ack_and_no_email():
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            _patch_provision(stack)
            sent = stack.enter_context(patch("app.modules.guard.routers.trial.send_template_email"))
            mint = stack.enter_context(patch("app.modules.guard.routers.trial._mint_challenge"))
            ok = client.post("/guard/trial/provision", json={"email": "u@example.com", "company": "A"})
            sent.reset_mock(); mint.reset_mock()
            bad = client.post("/guard/trial/provision", json={"email": "q390@euploading.com", "company": "A"})
        assert bad.status_code == 200 and bad.json() == ok.json()
        sent.assert_not_called()
        mint.assert_not_called()
    finally:
        _clear()


def test_redeem_blocked_domain_returns_generic_410():
    client = _client(MagicMock())
    ch = _mk_challenge(existing_user_id=None)
    ch = type(ch)(email="z@euploading.com", company=ch.company,
                  existing_user_id=None, created_at=ch.created_at)
    try:
        with ExitStack() as stack:
            _patch_redeem(stack, challenge=ch)
            create = stack.enter_context(patch("app.core.clerk.create_user"))
            resp = client.post("/guard/trial/redeem", json={"ct": "t"})
        assert resp.status_code == 410 and "challenge_invalid_or_expired" in resp.text
        create.assert_not_called()
    finally:
        _clear()


@pytest.mark.parametrize("path,payload", [
    ("/guard/trial/provision", {"email": "u@example.com", "company": "A"}),
    ("/guard/trial/redeem", {"ct": "t"}),
])
def test_kill_switch_pauses_both_steps(monkeypatch, path, payload):
    monkeypatch.setattr(settings, "guard_trial_enabled", False)
    client = _client(MagicMock())
    try:
        with ExitStack() as stack:
            _patch_provision(stack)
            _patch_redeem(stack, challenge=_mk_challenge(existing_user_id=None))
            resp = client.post(path, json=payload)
        assert resp.status_code == 503 and "trial_signups_paused" in resp.text
    finally:
        _clear()


def test_global_cap_is_configurable(monkeypatch):
    from app.modules.guard import trial_challenges as tc
    r = MagicMock()
    monkeypatch.setattr(tc, "_redis", lambda: r)
    monkeypatch.setattr(settings, "guard_trial_global_cap", 5)
    r.pipeline.return_value.execute.return_value = (5, True)
    assert tc.check_global_rate() is True
    r.pipeline.return_value.execute.return_value = (6, True)
    assert tc.check_global_rate() is False
