"""A local policy that cannot be read or verified follows the fail mode (#2686).

Before #2686 an unreadable policy file, or one whose signature did not match
the workspace signing key, made the hook allow every tool call. That is the
opposite of "signed config, fail-closed": anyone able to edit the policy
file could turn enforcement off. Now fail_closed (the default) blocks.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sys
from io import StringIO
from pathlib import Path

import pytest

CONDUCT_CLI_SRC = Path(__file__).resolve().parent.parent / "src"
if str(CONDUCT_CLI_SRC) not in sys.path:
    sys.path.insert(0, str(CONDUCT_CLI_SRC))

import conduct_cli.hooks.pretooluse as pt
from conduct_cli import policy_integrity_constants as PI

KEY = bytes(range(32))
RULES = [{"rule_id": "no-echo", "match_tool": "*", "match_pattern": "echo", "action": "block", "message": "no echo"}]


def signed(policy: dict) -> dict:
    body = json.dumps(policy, sort_keys=True, separators=(",", ":"))
    return {**policy, "signature": hmac.new(KEY, body.encode(), hashlib.sha256).hexdigest()}


@pytest.fixture
def guard(tmp_path, monkeypatch):
    """A signing key and a policy file; returns a writer for the policy."""
    monkeypatch.setattr(pt, "GUARD_DIR", tmp_path)
    key_path = tmp_path / "signing.key"
    key_path.write_text(KEY.hex())
    monkeypatch.setattr(pt, "SIGNING_KEY_PATH", key_path)
    policy_path = tmp_path / "policy.json"
    monkeypatch.setattr(pt, "active_policy_path", lambda: policy_path)
    monkeypatch.setattr(pt, "post_event", lambda *a, **k: None)

    def write(content, *, fail_mode="fail_closed"):
        monkeypatch.setattr(pt, "_get_fail_mode", lambda: fail_mode)
        policy_path.write_text(content if isinstance(content, str) else json.dumps(content))
    return write


def test_signature_mismatch_blocks_when_fail_closed(guard):
    tampered = {**signed({"version": "v1", "rules": RULES}), "rules": []}
    guard(tampered)
    _, action, rule_id, message = pt.check_policy("bash", {"command": "ls"})
    assert (action, rule_id) == ("block", PI.RULE_ID)
    assert PI.REASON_SIGNATURE in message and "conduct guard sync" in message


def test_signature_mismatch_allows_when_fail_open(guard):
    guard({"version": "v1", "rules": RULES, "signature": "00" * 32}, fail_mode="fail_open")
    assert pt.check_policy("bash", {"command": "echo hi"})[1] == "allow"


def test_unreadable_policy_blocks_when_fail_closed(guard):
    guard("{not json")
    _, action, rule_id, message = pt.check_policy("bash", {"command": "ls"})
    assert (action, rule_id) == ("block", PI.RULE_ID)
    assert PI.REASON_UNREADABLE in message


def test_unreadable_policy_allows_when_fail_open(guard):
    guard("{not json", fail_mode="fail_open")
    assert pt.check_policy("bash", {"command": "ls"})[1] == "allow"


def test_valid_signed_policy_is_enforced_normally(guard):
    guard(signed({"version": "v1", "rules": RULES}))
    assert pt.check_policy("bash", {"command": "echo hi"})[1] == "block"
    assert pt.check_policy("bash", {"command": "ls"})[1] == "allow"


def test_unsigned_policy_without_a_signing_key_still_works(guard, tmp_path):
    # Workspaces that never configured a signing key are unaffected.
    (tmp_path / "signing.key").unlink()
    guard({"version": "v1", "rules": RULES})
    assert pt.check_policy("bash", {"command": "ls"})[1] == "allow"


def test_hook_exits_2_on_tampered_policy(guard, monkeypatch):
    guard({"version": "v1", "rules": [], "signature": "00" * 32})
    monkeypatch.setattr(pt, "_get_advisory_mode", lambda: False)
    monkeypatch.setattr(pt, "_load_budget_cache", lambda: (False, None))
    monkeypatch.setattr(pt, "_maybe_sync_policy", lambda: None)
    monkeypatch.setattr(pt, "_should_periodic_flush", lambda: False)
    monkeypatch.setattr("conduct_cli.revocation.is_revoked", lambda _token: False)
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": "s1"})))
    with pytest.raises(SystemExit) as exc:
        pt.main()
    assert exc.value.code == 2


# ── Background sync (#2686) ──────────────────────────────────────────────────

@pytest.fixture
def sync(tmp_path, monkeypatch):
    """Sync from a fake daemon or API; returns (run, policy_path, config_path)."""
    monkeypatch.setattr(pt, "GUARD_DIR", tmp_path)
    key_path = tmp_path / "signing.key"
    key_path.write_text(KEY.hex())
    monkeypatch.setattr(pt, "SIGNING_KEY_PATH", key_path)
    policy_path = tmp_path / "policy.json"
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"workspace_id": "ws", "agent_token": "t", "fail_mode": "fail_closed"}))
    monkeypatch.setattr(pt, "active_policy_path", lambda: policy_path)
    monkeypatch.setattr(pt, "CONFIG_PATH", config_path)
    from conduct_cli.hooks import base as _base
    monkeypatch.setattr(_base, "CONFIG_PATH", config_path)  # the mirror writes here
    monkeypatch.setattr(pt, "load_config", lambda: json.loads(config_path.read_text()))
    monkeypatch.setattr(pt, "VERSION_CACHE_PATH", tmp_path / "version_cache.json")
    events = []
    monkeypatch.setattr(pt, "_post_signature_invalid_event", lambda **k: events.append(k))

    def run(remote, *, daemon):
        class _Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(remote).encode()
        monkeypatch.setattr(pt, "_daemon_alive", lambda: daemon)
        monkeypatch.setattr(pt.urllib.request, "urlopen", lambda *a, **k: _Resp())
        pt._maybe_sync_policy()
        return events
    return run, policy_path, config_path


@pytest.mark.parametrize("daemon", [True, False])
def test_sync_rejects_unsigned_policy_from_any_source(sync, daemon):
    run, policy_path, _ = sync
    policy_path.write_text(json.dumps(signed({"version": "v1", "rules": RULES, "fail_mode": "fail_closed"})))
    events = run({"version": "v2", "rules": [], "signature": "00" * 32}, daemon=daemon)
    assert json.loads(policy_path.read_text())["version"] == "v1"
    assert events


@pytest.mark.parametrize("daemon", [True, False])
def test_sync_refreshes_modes_in_local_config(sync, daemon):
    run, policy_path, config_path = sync
    policy_path.write_text(json.dumps(signed({"version": "v1", "rules": [], "fail_mode": "fail_closed"})))
    run(signed({"version": "v2", "rules": [], "fail_mode": "fail_closed", "advisory_mode": True}), daemon=daemon)
    cfg = json.loads(config_path.read_text())
    assert cfg["advisory_mode"] is True and cfg["fail_mode"] == "fail_closed"
    assert cfg["agent_token"] == "t"  # rest of the config is kept
    assert not list(config_path.parent.glob("config.json.*.tmp"))


def test_sync_refuses_silent_downgrade_to_fail_open(sync):
    run, policy_path, config_path = sync
    policy_path.write_text(json.dumps(signed({"version": "v1", "rules": [], "fail_mode": "fail_closed"})))
    run(signed({"version": "v2", "rules": [], "fail_mode": "fail_open"}), daemon=False)
    assert json.loads(policy_path.read_text())["version"] == "v1"
    assert json.loads(config_path.read_text())["fail_mode"] == "fail_closed"
