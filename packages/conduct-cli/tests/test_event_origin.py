"""Event origin: hook payload fields and gateway origin headers."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import uuid

import pytest

from conduct_cli import event_origin, origin_constants as C
from conduct_cli.guard_commands import gateway, gateway_headers
from conduct_cli.hooks import base, posttooluse

DEVICE = "6f1c2b8e-1d2a-4f3b-9c4d-5e6f7a8b9c0d"
HEADERS = {C.HEADER_DEVICE_ID: DEVICE, C.HEADER_HOSTNAME: "dev-box", C.HEADER_OS: "macOS 15.5 arm64"}
posix_only = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX shell")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(base.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(gateway, "CONDUCT_DIR", tmp_path / ".conduct")
    monkeypatch.setattr(gateway, "PROXY_ENV_FILE", tmp_path / ".conduct" / "env")
    return tmp_path


@pytest.fixture
def fixed_headers(monkeypatch):
    monkeypatch.setattr(gateway_headers, "gateway_headers", lambda: dict(HEADERS))


# ── OS formatting and sanitizing ────────────────────────────────────────────

@pytest.mark.parametrize("args, kwargs, expected", [
    (("Darwin", "24.5.0", "arm64"), {"mac_release": "15.5"}, "macOS 15.5 arm64"),
    (("Linux", "6.8.0-45-generic", "x86_64"), {}, "Linux 6.8 x86_64"),
    (("Windows", "10", "AMD64"), {"win_version": "10.0.22631"}, "Windows 11"),
    (("Windows", "10", "AMD64"), {"win_version": "10.0.19045"}, "Windows 10"),
    (("FreeBSD", "14.0-RELEASE", "amd64"), {}, "FreeBSD 14.0-RELEASE amd64"),
])
def test_format_os_per_platform(args, kwargs, expected):
    assert event_origin.format_os(*args, **kwargs) == expected


def test_os_info_reads_platform(monkeypatch):
    p = event_origin.platform
    monkeypatch.setattr(p, "system", lambda: "Darwin")
    monkeypatch.setattr(p, "release", lambda: "24.5.0")
    monkeypatch.setattr(p, "machine", lambda: "arm64")
    monkeypatch.setattr(p, "mac_ver", lambda: ("15.5", ("", "", ""), "arm64"))
    event_origin.os_info.cache_clear()
    try:
        assert event_origin.os_info() == "macOS 15.5 arm64"
    finally:
        event_origin.os_info.cache_clear()


def test_sanitize_strips_control_characters_and_caps():
    assert event_origin.sanitize("ho\x00st\n\x1b[31mname\x7f", 255) == "host[31mname"
    assert len(event_origin.sanitize("a" * 400, C.HOSTNAME_MAX)) == 255
    assert len(event_origin.format_os("Linux", "6" + ".1" * 200, "x86_64")) <= C.OS_INFO_MAX
    assert event_origin.sanitize("\x01\x02", 10) is None
    assert event_origin.sanitize(None, 10) is None


def test_hostname_is_sanitized(monkeypatch):
    monkeypatch.setattr(event_origin.platform, "node", lambda: "box\r\nInjected: 1" + "x" * 300)
    value = event_origin.hostname()
    assert "\n" not in value and "\r" not in value and len(value) == 255


def test_header_values_are_printable_ascii(monkeypatch):
    monkeypatch.setattr(event_origin, "device_id", lambda: DEVICE)
    monkeypatch.setattr(event_origin, "hostname", lambda: "café-box")
    monkeypatch.setattr(event_origin, "os_info", lambda: None)
    assert event_origin.gateway_headers() == {C.HEADER_DEVICE_ID: DEVICE, C.HEADER_HOSTNAME: "caf-box"}


def test_device_id_is_the_scan_sync_id(home):
    from conduct_cli.guard_commands.inventory import device_id
    assert event_origin.device_id() == device_id()
    uuid.UUID(event_origin.device_id())


# ── Hook payloads ───────────────────────────────────────────────────────────

def _origin(monkeypatch):
    monkeypatch.setattr(event_origin, "hostname", lambda: "dev-box")
    monkeypatch.setattr(event_origin, "os_info", lambda: "Linux 6.8 x86_64")
    monkeypatch.setattr(event_origin, "device_id", lambda: DEVICE)
    monkeypatch.setattr(event_origin, "client_version", lambda: "9.9.9")


def test_post_event_payload_carries_origin_contract(home, monkeypatch):
    _origin(monkeypatch)
    appended = []
    monkeypatch.setattr(base, "load_config", lambda: {"api_url": "https://api.test", "workspace_id": "w"})
    monkeypatch.setattr(base, "detect_ai_tool", lambda: "claude_code")
    monkeypatch.setattr(base, "journal_append", lambda payload, api_url: appended.append(payload))
    monkeypatch.setattr(base, "ensure_drain_daemon", lambda _path: None)
    base.post_event("bash", {"command": "ls"}, "allowed")
    payload = json.loads(appended[0])
    assert {k: payload[k] for k in ("hostname", "os_info", "device_id", "client_version")} == {
        "hostname": "dev-box", "os_info": "Linux 6.8 x86_64", "device_id": DEVICE, "client_version": "9.9.9"}


def test_usage_payload_carries_origin_contract(monkeypatch):
    _origin(monkeypatch)
    appended = []
    monkeypatch.setattr(posttooluse, "load_config", lambda: {"api_url": "https://api.test", "workspace_id": "w"})
    monkeypatch.setattr(posttooluse, "journal_append", lambda p, u, endpoint: appended.append(p))
    monkeypatch.setattr(posttooluse, "ensure_drain_daemon", lambda _p: None)
    posttooluse._post_usage("s", "bash", 1, 2, 3)
    payload = json.loads(appended[0])
    assert payload["device_id"] == DEVICE and payload["client_version"] == "9.9.9"
    assert payload["hostname"] == "dev-box" and payload["os_info"] == "Linux 6.8 x86_64"


# ── Claude Code: ANTHROPIC_CUSTOM_HEADERS merge ─────────────────────────────

def _source(env_file, existing=None):
    """Source the env file twice in sh; return the resulting header value."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(env_file.parent.parent)}
    if existing is not None:
        env[C.CLAUDE_HEADERS_ENV] = existing
    script = f'. "{env_file}"; . "{env_file}"; printf "%s|%s" "${{{C.CLAUDE_HEADERS_ENV}-UNSET}}" "${{{C.CLAUDE_HEADERS_ENV}+set}}"'
    out = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True, check=True).stdout
    value, _, is_set = out.rpartition("|")
    return value if is_set else None


@posix_only
def test_claude_headers_merge_keep_user_lines_and_are_idempotent(home, fixed_headers, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    gateway._write_proxy_env("tok", "https://gw.example/gateway/v1")
    env_file = home / ".conduct" / "env"
    expected = "\n".join(f"{k}: {v}" for k, v in HEADERS.items())
    assert _source(env_file) == expected
    stale = "X-Team: blue\nx-conductai-hostname: old-host\nX-ConductAI-OS: old"
    assert _source(env_file, stale) == "X-Team: blue\n" + expected
    # Re-sync rewrites one block, never appends a second one.
    gateway._write_proxy_env("tok", "https://gw.example/gateway/v1")
    assert env_file.read_text().count(C.BLOCK_BEGIN) == 1


@posix_only
def test_claude_tool_remove_strips_only_conduct_headers(home, fixed_headers, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    gateway._write_proxy_env("tok", "https://gw.example/gateway/v1")
    env_file = home / ".conduct" / "env"
    from conduct_cli.guard_commands import tool_lifecycle
    monkeypatch.setattr(tool_lifecycle, "disabled", lambda tool: tool == "claude-code")
    gateway._write_private_env(env_file, env_file.read_text())
    text = env_file.read_text()
    assert DEVICE not in text and text.count(C.BLOCK_BEGIN) == 1
    with_conduct = "X-Team: blue\n" + "\n".join(f"{k}: {v}" for k, v in HEADERS.items())
    assert _source(env_file, with_conduct) == "X-Team: blue"
    assert _source(env_file, "x-conductai-device-id: " + DEVICE) is None
    assert _source(env_file) is None


def test_windows_block_merges_and_disables(fixed_headers):
    enabled = "\n".join(gateway_headers.claude_env_lines(windows=True))
    assert f"'x-conductai-device-id: {DEVICE}'" in enabled
    assert "-notmatch '^x-conductai-(device-id|hostname|os)\\s*:'" in enabled
    disabled = gateway_headers.disable_claude_block("pre\n" + enabled + "\npost", windows=True)
    assert DEVICE not in disabled and disabled.startswith("pre\n") and disabled.endswith("\npost")
    assert "Remove-Item Env:ANTHROPIC_CUSTOM_HEADERS" in disabled


def test_powershell_quotes_are_escaped(monkeypatch):
    monkeypatch.setattr(gateway_headers, "gateway_headers", lambda: {C.HEADER_HOSTNAME: "o'brien"})
    assert "'x-conductai-hostname: o''brien'" in "\n".join(gateway_headers.claude_env_lines(windows=True))


def test_copilot_reader_ignores_origin_block(home, fixed_headers, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    gateway._write_proxy_env("cond_agt_x", "https://gw.example/gateway/v1")
    from conduct_cli.guard_commands.copilot import read_values
    assert read_values(home / ".conduct" / "env") is not None


# ── Codex: provider http_headers ────────────────────────────────────────────

def test_codex_provider_carries_origin_headers(home, fixed_headers):
    import tomlkit
    (home / ".codex").mkdir()
    config = home / ".codex" / "config.toml"
    assert gateway._configure_codex_proxy("https://gw.example/gateway/v1")
    assert gateway._configure_codex_proxy("https://gw.example/gateway/v1")
    provider = tomlkit.parse(config.read_text()).unwrap()["model_providers"]["conduct"]
    assert provider["http_headers"] == HEADERS
