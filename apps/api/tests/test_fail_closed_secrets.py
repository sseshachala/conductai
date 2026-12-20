"""Missing/empty secrets must fail closed outside local (fail-open sweep)."""
import asyncio

import pytest

from app.core import crypto
from app.core.config import settings
from app.routers import playbooks


def _verify(token="t"):
    return asyncio.run(playbooks._verify_recaptcha(token))


def test_recaptcha_unset_rejects_outside_local(monkeypatch):
    monkeypatch.setattr(settings, "recaptcha_secret_key", "")
    monkeypatch.setattr(settings, "environment", "production")
    assert _verify() is False


@pytest.mark.parametrize("env", ["staging", "prod", ""])
def test_recaptcha_unset_rejects_unknown_envs(monkeypatch, env):
    monkeypatch.setattr(settings, "recaptcha_secret_key", "")
    monkeypatch.setattr(settings, "environment", env)
    assert _verify() is False


def test_recaptcha_unset_allowed_locally(monkeypatch):
    monkeypatch.setattr(settings, "recaptcha_secret_key", "")
    monkeypatch.setattr(settings, "environment", "development")
    assert _verify() is True


def test_default_encryption_key_refused_outside_local(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", crypto._DEV_KEY)
    monkeypatch.setattr(settings, "environment", "staging")
    with pytest.raises(RuntimeError):
        crypto._key()
    monkeypatch.setattr(settings, "environment", "development")
    assert len(crypto._key()) == 32


@pytest.mark.parametrize("mod,fn", [
    ("app.routers.email_templates", "_require_admin"),
    ("app.routers.eval_reports", "_require_super_admin"),
])
def test_admin_secret_unset_or_wrong_rejected(monkeypatch, mod, fn):
    import importlib
    from fastapi import HTTPException
    m = importlib.import_module(mod)
    check = getattr(m, fn)
    monkeypatch.setattr(settings, "admin_secret", "")
    for hdr in (None, "", "x"):
        with pytest.raises(HTTPException):
            check(hdr)
    monkeypatch.setattr(settings, "admin_secret", "s3cret-value")
    with pytest.raises(HTTPException):
        check(None)
    with pytest.raises(HTTPException):
        check("wrong")
    assert check("s3cret-value") is None
