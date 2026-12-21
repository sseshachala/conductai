"""Gatekeeper tests never touch real DNS.

signup.no_mx would otherwise resolve test domains over the network. By
default every lookup times out, which the rule treats as unknown (no
finding); tests that exercise DNS patch the resolver themselves.
"""
import dns.exception
import pytest


@pytest.fixture(autouse=True)
def _no_real_dns(monkeypatch):
    from app.modules.gatekeeper.rules import signup_mx

    def _timeout(*_a, **_k):
        raise dns.exception.Timeout()

    monkeypatch.setattr(signup_mx.dns.resolver, "resolve", _timeout)
