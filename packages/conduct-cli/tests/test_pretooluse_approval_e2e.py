"""Hook-layer approval gate: bound, single-use approvals and per-surface waits (#2687).

The Guard API is the only mocked boundary (urllib). Covers the gate contract
(proceed only when the server consumed the approval), the surface-aware wait
(Claude Code / Codex poll ``/redeem``; Copilot CLI, Cursor, Windsurf and
unknown surfaces deny immediately with an actionable message), fail-closed
behavior when the API is unreachable, and the installed hook timeouts.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

import conduct_cli.hooks.approval_client as client
import conduct_cli.hooks.pretooluse as pt
from conduct_cli import approval_constants as C

PENDING = {"decision": "pending", "id": "req-1", "url": "https://ui/req-1", "status": "pending",
           "expires_at": "2026-12-12T12:30:00+00:00", "client_wait_sec": 240, "consumed": False}
PROCEED = {"decision": "proceed", "id": "req-1", "url": "https://ui/req-1", "status": "approved",
           "consumed": True, "client_wait_sec": 0}
REJECTED = {"decision": "denied", "id": "req-1", "status": "rejected", "reason": "approval request was rejected",
            "consumed": False, "client_wait_sec": 0}


def _response(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    resp.__enter__ = lambda self: self
    resp.__exit__ = lambda self, *a: False
    return resp


class FakeApi:
    """Records requests; replies with the first payload, then the poll sequence."""

    def __init__(self, first, polls=()):
        self.first, self.polls, self.requests = first, list(polls), []

    def __call__(self, req, timeout=None):
        self.requests.append((req.full_url, json.loads(req.data or b"{}"), timeout))
        if len(self.requests) == 1:
            return _response(self.first)
        return _response(self.polls[min(len(self.requests) - 2, len(self.polls) - 1)])


@pytest.fixture()
def config(monkeypatch):
    monkeypatch.setattr(client, "load_config", lambda: {
        "workspace_id": "ws-test", "agent_token": "cond_agt_test", "api_url": "https://api.example.test"})


@pytest.fixture()
def fast_clock(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(client.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(client.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    return clock


def _surface(monkeypatch, label):
    monkeypatch.setattr(client, "detect_ai_tool", lambda: label)


def _request():
    return client.request_approval("bash", {"command": "rm -rf build"}, "danger-rm", "risky", "s-1")


class TestGateContract:
    def test_consumed_approval_proceeds(self, config, monkeypatch):
        _surface(monkeypatch, "claude-code")
        with patch("urllib.request.urlopen", FakeApi(PROCEED)):
            assert _request().status == C.APPROVED

    def test_unconsumed_proceed_is_not_permission(self, config, monkeypatch):
        _surface(monkeypatch, "claude-code")
        with patch("urllib.request.urlopen", FakeApi({**PROCEED, "consumed": False})):
            assert _request().status == C.DENIED

    def test_rejected_is_denied(self, config, monkeypatch):
        _surface(monkeypatch, "claude-code")
        with patch("urllib.request.urlopen", FakeApi(REJECTED)):
            outcome = _request()
        assert outcome.status == C.DENIED and "rejected" in outcome.reason

    def test_create_sends_surface_and_full_payload(self, config, monkeypatch):
        _surface(monkeypatch, "codex-cli")
        api = FakeApi(PROCEED)
        with patch("urllib.request.urlopen", api):
            _request()
        url, body, timeout = api.requests[0]
        assert url.endswith("/guard/approvals?workspace_id=ws-test")
        assert body["surface"] == "codex" and body["tool_input"] == {"command": "rm -rf build"}
        assert timeout == C.CREATE_TIMEOUT_SEC


class TestSurfaceWait:
    @pytest.mark.parametrize("label", ["claude-code", "codex-cli"])
    def test_waiting_surface_polls_redeem_and_consumes(self, label, config, fast_clock, monkeypatch):
        _surface(monkeypatch, label)
        api = FakeApi(PENDING, [PENDING, PROCEED])
        with patch("urllib.request.urlopen", api):
            assert _request().status == C.APPROVED
        url, body, _ = api.requests[-1]
        assert url.startswith("https://api.example.test/guard/approvals/req-1/redeem")
        assert body == {"tool_name": "bash", "tool_input": {"command": "rm -rf build"},
                        "surface": client.surface()}

    @pytest.mark.parametrize("label", ["copilot-cli", "cursor", "windsurf", "unknown"])
    def test_short_timeout_surfaces_return_pending_without_waiting(self, label, config, monkeypatch):
        _surface(monkeypatch, label)
        monkeypatch.setattr(client.time, "sleep", lambda _s: pytest.fail("must not wait"))
        api = FakeApi(PENDING)
        with patch("urllib.request.urlopen", api):
            outcome = _request()
        assert outcome.status == C.PENDING and len(api.requests) == 1
        assert outcome.request_id == "req-1" and outcome.url == "https://ui/req-1"

    def test_server_wait_zero_wins_over_local_cap(self, config, monkeypatch):
        _surface(monkeypatch, "claude-code")
        monkeypatch.setattr(client.time, "sleep", lambda _s: pytest.fail("must not wait"))
        with patch("urllib.request.urlopen", FakeApi({**PENDING, "client_wait_sec": 0})):
            assert _request().status == C.PENDING

    def test_wait_is_bounded_by_local_cap(self, config, fast_clock, monkeypatch):
        _surface(monkeypatch, "claude-code")
        api = FakeApi({**PENDING, "client_wait_sec": 10_000}, [PENDING])
        with patch("urllib.request.urlopen", api):
            assert _request().status == C.PENDING
        assert fast_clock["t"] <= C.CLIENT_MAX_WAIT_SEC["claude-code"]

    def test_transient_poll_error_keeps_waiting(self, config, fast_clock, monkeypatch):
        _surface(monkeypatch, "claude-code")
        calls = {"n": 0}

        def flaky(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return _response(PENDING)
            if calls["n"] == 2:
                raise OSError("reset")
            return _response(PROCEED)
        with patch("urllib.request.urlopen", flaky):
            assert _request().status == C.APPROVED


class TestUnavailable:
    def test_missing_config(self, monkeypatch):
        monkeypatch.setattr(client, "load_config", lambda: {"api_url": "https://api.example.test"})
        assert _request().status == C.UNAVAILABLE

    def test_network_error(self, config, monkeypatch):
        _surface(monkeypatch, "claude-code")
        with patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
            assert _request().status == C.UNAVAILABLE


@pytest.fixture()
def hook_env(tmp_path, monkeypatch, config):
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps({"version": "test", "rules": [{
        "rule_id": "danger-rm", "match_tool": "shell", "match_pattern": r"\brm\s+-rf\b",
        "action": "approval", "message": "rm -rf needs human approval"}]}))
    monkeypatch.setattr(pt, "active_policy_path", lambda: pol)
    monkeypatch.setattr(pt, "load_config", client.load_config)  # never read a developer's config
    monkeypatch.setattr(pt, "_verify_policy_signature", lambda _: True)
    monkeypatch.setattr(pt, "_get_advisory_mode", lambda: False)
    monkeypatch.setattr(pt, "_maybe_sync_policy", lambda: None)
    monkeypatch.setattr(pt, "_should_periodic_flush", lambda: False)
    monkeypatch.setattr(pt, "_load_budget_cache", lambda: (False, None))
    monkeypatch.setenv("CONDUCT_APPROVAL_OPEN_BROWSER", "0")
    events = []
    monkeypatch.setattr(pt, "post_event", lambda *a, **kw: events.append(a))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "session_id": "sess-e2e", "tool_name": "Bash", "tool_input": {"command": "rm -rf /tmp/xxx"}})))
    return events


def _run_main(api):
    with patch("urllib.request.urlopen", api), pytest.raises(SystemExit) as exc:
        pt.main()
    return exc.value.code


class TestHookMain:
    def test_consumed_approval_exits_zero(self, hook_env, monkeypatch):
        _surface(monkeypatch, "claude-code")
        assert _run_main(FakeApi(PROCEED)) == 0
        assert hook_env[-1][2] == "allowed" and "[approval:approved]" in hook_env[-1][4]

    def test_pending_on_copilot_is_explicit_deny(self, hook_env, monkeypatch, capsys):
        _surface(monkeypatch, "copilot-cli")
        assert _run_main(FakeApi(PENDING)) == 2
        out = capsys.readouterr().out
        assert out.startswith("[ConductGuard] APPROVAL PENDING")
        assert "req-1" in out and "https://ui/req-1" in out and "retry" in out
        assert hook_env[-1][2] == "blocked" and "[approval:pending]" in hook_env[-1][4]

    def test_unreachable_api_fails_closed_even_when_fail_open(self, hook_env, monkeypatch, capsys):
        _surface(monkeypatch, "claude-code")
        monkeypatch.setattr(pt, "_get_fail_mode", lambda: "fail_open")
        with patch("urllib.request.urlopen", side_effect=OSError("down")), pytest.raises(SystemExit) as exc:
            pt.main()
        assert exc.value.code == 2
        assert "fail closed" in capsys.readouterr().out


class TestInstalledTimeouts:
    """Each surface's installed hook timeout must cover its approval wait."""

    @pytest.fixture()
    def lifecycle(self, tmp_path, monkeypatch):
        from conduct_cli.guard_commands import tool_lifecycle
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.setattr(tool_lifecycle.shared, "GUARD_DIR", tmp_path / ".conduct")
        for variable in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR"):
            monkeypatch.delenv(variable, raising=False)
        return tool_lifecycle

    @pytest.mark.parametrize("tool,surface", [("claude-code", "claude-code"), ("codex", "codex")])
    def test_waiting_surfaces_get_timeout_above_wait(self, lifecycle, tool, surface):
        from conduct_cli.tool_adapters import ADAPTERS
        ADAPTERS[tool].root().mkdir(parents=True)
        lifecycle.configure_hooks(tool, "python", Path("hook.py"))
        name = "settings.json" if tool == "claude-code" else "hooks.json"
        config = json.loads((ADAPTERS[tool].root() / name).read_text())
        pre = [entry for group in config["hooks"]["PreToolUse"] for entry in group["hooks"]]
        assert pre and all(entry["timeout"] == C.APPROVAL_HOOK_TIMEOUT_SEC for entry in pre)
        budget = C.CLIENT_MAX_WAIT_SEC[surface] + C.CREATE_TIMEOUT_SEC + C.POLL_TIMEOUT_SEC
        assert C.APPROVAL_HOOK_TIMEOUT_SEC > budget
        post = [entry for group in config["hooks"]["PostToolUse"] for entry in group["hooks"]]
        assert all("timeout" not in entry for entry in post)

    @pytest.mark.parametrize("surface", ["copilot-cli", "cursor", "windsurf"])
    def test_short_timeout_surfaces_never_wait(self, surface):
        assert client.local_wait_cap(surface) == 0


@pytest.mark.parametrize("code,stdout,expected", [
    (2, "[ConductGuard] APPROVAL PENDING - x\n  decide: https://ui/req-1", "APPROVAL PENDING"),
    (2, "private tool output", "Conduct Guard blocked"),
    (1, "[ConductGuard] crash text", "Conduct Guard blocked"),
])
def test_copilot_forwards_only_guard_deny_text(code, stdout, expected, monkeypatch):
    from conduct_cli.hooks import copilot
    monkeypatch.setattr(copilot.subprocess, "run", Mock(return_value=SimpleNamespace(
        returncode=code, stdout=stdout, stderr="")))
    result = copilot.run("pre", Path("hook.py"), {"toolName": "bash", "toolArgs": {"command": "ls"}})
    assert result["permissionDecision"] == "deny"
    assert expected in result["permissionDecisionReason"]
    assert "private" not in result["permissionDecisionReason"]


@pytest.mark.parametrize("surface", ["cursor", "windsurf"])
def test_editors_show_pending_message(surface, tmp_path, monkeypatch, capsys):
    from conduct_cli.hooks import base, editors
    monkeypatch.setattr(base, "load_config", lambda: {"workspace_id": "test"})
    monkeypatch.setattr(base, "active_policy_path", lambda: tmp_path)
    pending = "[ConductGuard] APPROVAL PENDING - x\n  decide: https://ui/req-1"
    monkeypatch.setattr(editors.subprocess, "run", Mock(return_value=SimpleNamespace(
        returncode=2, stdout=pending, stderr="")))
    payload = ({"tool_name": "Shell", "tool_input": {"command": "ls"}} if surface == "cursor" else
               {"agent_action_name": "pre_run_command", "tool_info": {"command_line": "ls"}})
    monkeypatch.setattr(sys, "argv", ["editors", surface, "pre"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    with pytest.raises(SystemExit) as exc:
        editors.main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    if surface == "cursor":
        body = json.loads(captured.out)
        assert body["permission"] == "deny" and "https://ui/req-1" in body["user_message"]
    else:
        assert "https://ui/req-1" in captured.err
