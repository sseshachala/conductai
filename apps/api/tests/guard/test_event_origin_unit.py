"""Request-origin parsing and client-IP resolution (pure, no database)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.modules.guard.request_origin import (
    clean, current_origin, origin_from_headers, parse_user_agent, set_current_origin,
)
from app.modules.guard.routers import events_common as events


@pytest.mark.parametrize("ua,tool,version", [
    ("claude-cli/2.1.3 (external, cli)", "claude-code", "2.1.3"),
    ("claude-code/1.0.5", "claude-code", "1.0.5"),
    ("codex_cli_rs/0.46.0 (Mac OS 15.0; arm64) iTerm.app/3.5", "codex", "0.46.0"),
    ("Codex Desktop/1.2.0", "codex", "1.2.0"),
    ("GitHubCopilotChat/0.22.4", "copilot", "0.22.4"),
    ("copilot-cli/0.0.340", "copilot", "0.0.340"),
    ("Cursor/0.45.1", "cursor", "0.45.1"),
    ("Anthropic/Python 0.40.0", "anthropic-sdk", "0.40.0"),
    ("curl/8.4.0", "unknown", None),
    ("", "unknown", None),
    (None, "unknown", None),
    ("\x00\x1b[31m!!!", "unknown", None),
])
def test_user_agent_parsing(ua, tool, version):
    assert parse_user_agent(ua) == (tool, version)


def test_clean_strips_control_chars_and_caps():
    assert clean("host\x00\r\nname\x1b[0m", 255) == "hostname[0m"
    assert clean("x" * 500, 64) == "x" * 64
    assert clean("   ", 10) is None and clean(None, 10) is None


def test_headers_become_origin_with_precedence_and_sanitising():
    o = origin_from_headers({
        "x-conductai-session-id": "sess-1", "x-conduct-session-id": "legacy",
        "x-claude-code-session-id": "cc", "x-conductai-hostname": "Sudhi-MBP\n",
        "x-conductai-os": "macOS 15", "x-conductai-device-id": "d" * 200,
        "user-agent": "claude-cli/2.1.3 (external, cli)",
    }, "73.1.2.3")
    assert (o.session_id, o.hostname, o.os_info) == ("sess-1", "Sudhi-MBP", "macOS 15")
    assert len(o.device_id) == 64 and o.ai_tool == "claude-code" and o.client_version == "2.1.3"
    assert o.client_ip == "73.1.2.3"


def test_session_header_fallbacks():
    assert origin_from_headers({"x-conduct-session-id": "legacy", "x-claude-code-session-id": "cc"}).session_id == "legacy"
    assert origin_from_headers({"x-claude-code-session-id": "cc"}).session_id == "cc"
    assert origin_from_headers({}).session_id is None


def test_context_default_is_empty():
    set_current_origin(None)
    assert current_origin().client_ip is None


def _req(*, peer, xff=None, cf=None):
    headers = {}
    if xff:
        headers["x-forwarded-for"] = xff
    if cf:
        headers["cf-connecting-ip"] = cf
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer))


def _settings(trusted="10.0.0.0/8", cloudflare=""):
    return SimpleNamespace(trusted_proxy_cidrs=trusted, cloudflare_proxy_cidrs=cloudflare)


def test_cf_connecting_ip_honoured_from_trusted_peer():
    with patch.object(events, "settings", _settings()):
        assert events._client_ip_from(_req(peer="10.1.1.1", cf="73.5.6.7")) == "73.5.6.7"


def test_cf_connecting_ip_ignored_from_untrusted_peer():
    with patch.object(events, "settings", _settings()):
        assert events._client_ip_from(_req(peer="203.0.113.9", cf="73.5.6.7")) == "203.0.113.9"


def test_cf_connecting_ip_ignored_without_trusted_cidrs():
    with patch.object(events, "settings", _settings(trusted="")):
        assert events._client_ip_from(_req(peer="10.1.1.1", cf="73.5.6.7")) == "10.1.1.1"


def test_cf_connecting_ip_garbage_value_falls_back():
    with patch.object(events, "settings", _settings()):
        assert events._client_ip_from(_req(peer="10.1.1.1", xff="9.9.9.9", cf="not-an-ip")) == "9.9.9.9"


def test_cf_connecting_ip_requires_cloudflare_edge_when_configured():
    cfg = _settings(cloudflare="173.245.48.0/20")
    with patch.object(events, "settings", cfg):
        via_cf = _req(peer="10.1.1.1", xff="173.245.48.9", cf="73.5.6.7")
        assert events._client_ip_from(via_cf) == "73.5.6.7"
        direct = _req(peer="10.1.1.1", xff="198.51.100.7", cf="73.5.6.7")  # forged header, not via CF
        assert events._client_ip_from(direct) == "198.51.100.7"
