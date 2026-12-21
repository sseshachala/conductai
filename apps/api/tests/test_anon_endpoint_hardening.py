"""Hardening of anonymous endpoints: unforgeable client IP, per-IP caps, size caps."""
from __future__ import annotations

from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core import anon_limit, client_ip
from app.core import anon_limit_constants as C
from app.core.config import settings


def _req(xff: str | None = None, peer: str = "10.0.0.9"):
    headers = {"x-forwarded-for": xff} if xff is not None else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer))


# ── client IP ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("xff,expected", [
    ("203.0.113.77, 198.51.100.4, 104.16.0.1", "198.51.100.4"),  # forged leftmost ignored
    ("198.51.100.4, 104.16.0.1", "198.51.100.4"),
    ("198.51.100.4:51234, 104.16.0.1", "198.51.100.4"),          # ip:port
    ("[2001:db8::5]:443, 104.16.0.1", "2001:db8::5"),             # [v6]:port
])
def test_hop_from_right_is_used(monkeypatch, xff, expected):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    assert client_ip.peer_ip(_req(xff)) == expected


def test_too_few_hops_falls_back_to_peer(monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    assert client_ip.peer_ip(_req("104.16.0.1")) == "10.0.0.9"


def test_hops_disabled_uses_peer(monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 0)
    assert client_ip.peer_ip(_req("203.0.113.77, 104.16.0.1")) == "10.0.0.9"


def test_trial_and_audit_ip_helpers_ignore_forged_hop(monkeypatch):
    from app.modules.guard.routers.events_common import _client_ip_from
    from app.modules.guard.trial_challenges import client_ip_from
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "")
    req = _req("203.0.113.77, 198.51.100.4, 104.16.0.1")
    assert client_ip_from(req) == "198.51.100.4"
    assert _client_ip_from(req) == "198.51.100.4"


# ── per-IP cap ───────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _limits_on(monkeypatch):
    monkeypatch.setattr(settings, "anon_limit_enabled", True)


def test_cap_enforced_per_ip(monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    r = fakeredis.FakeRedis()
    a = _req("198.51.100.4, 104.16.0.1")
    b = _req("198.51.100.5, 104.16.0.1")
    for _ in range(3):
        anon_limit.enforce("t", a, 3, redis_client=r)
    with pytest.raises(HTTPException) as exc:
        anon_limit.enforce("t", a, 3, redis_client=r)
    assert exc.value.status_code == 429
    anon_limit.enforce("t", b, 3, redis_client=r)  # other client unaffected


def test_forged_header_does_not_reset_cap(monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    r = fakeredis.FakeRedis()
    for i in range(2):
        anon_limit.enforce("t", _req(f"203.0.113.{i}, 198.51.100.4, 104.16.0.1"), 2, redis_client=r)
    with pytest.raises(HTTPException):
        anon_limit.enforce("t", _req("203.0.113.99, 198.51.100.4, 104.16.0.1"), 2, redis_client=r)


def test_redis_down_fails_open():
    class Down:
        def pipeline(self):
            raise ConnectionError("down")
    anon_limit.enforce("t", _req(), 1, redis_client=Down())
    anon_limit.enforce("t", _req(), 1, redis_client=Down())


# ── size caps ────────────────────────────────────────────────────────────────

def _event(**kw):
    from app.modules.telemetry.routes import EventIn
    base = {"tool": "conduct-cli", "version": "1", "event_type": "info", "message": "m"}
    return EventIn(**{**base, **kw})


def test_telemetry_context_bounded():
    _event(context={"k": "v"})
    with pytest.raises(ValidationError):
        _event(context={f"k{i}": i for i in range(C.TELEMETRY_CONTEXT_MAX_KEYS + 1)})
    with pytest.raises(ValidationError):
        _event(context={"blob": "x" * (C.TELEMETRY_CONTEXT_MAX_BYTES + 1)})


def test_share_token_length_capped():
    from app.routers.share import resolve_share
    with pytest.raises(HTTPException) as exc:
        resolve_share("a" * (C.SHARE_TOKEN_MAX_LEN + 1), db=None)
    assert exc.value.status_code == 404


def test_dcr_rejects_overlong_redirect_uri():
    from app.modules.auth.oauth.dcr import _validate_redirect_uris
    with pytest.raises(HTTPException) as exc:
        _validate_redirect_uris(["https://example.com/" + "a" * C.REDIRECT_URI_MAX_LEN])
    assert exc.value.status_code == 400


def test_admin_approve_refuses_short_secret(monkeypatch):
    from app.routers import projects
    monkeypatch.setattr(projects.settings, "admin_secret", "short")
    monkeypatch.setattr(anon_limit, "enforce", lambda *a, **k: None)
    with pytest.raises(HTTPException) as exc:
        projects.admin_approve(body={"workspace_id": "x"}, request=_req(), x_admin_secret="short", db=None)
    assert exc.value.status_code == 403
