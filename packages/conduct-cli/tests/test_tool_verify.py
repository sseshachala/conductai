"""`conduct guard tool verify` (#2696): configured / observed / verified are separate,
canaries are harmless and correlated, and only verified evidence claims enforcement.
The API boundary (evidence lookup) and the hook subprocess are mocked."""
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conduct_cli.guard_commands import tool_canary, tool_lifecycle as lifecycle, tool_verify
from conduct_cli.guard_commands import verify_constants as C
from conduct_cli.guard_commands.tool_report import render_verify
from conduct_cli.tool_adapters import ADAPTERS

CLIENTS = ["claude-code", "codex", "copilot-cli", "cursor", "windsurf"]


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(lifecycle.shared, "GUARD_DIR", tmp_path / ".conduct")
    for variable in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(variable, raising=False)
    from conduct_cli.hooks import base
    policy = tmp_path / ".conduct" / "policy.json"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text(json.dumps({"version": "2026-12-11T00:00:00Z-abcdef0123456789",
                                  "rules": [{"rule_id": C.CANARY_RULE_ID, "action": "block"}]}))
    monkeypatch.setattr(base, "POLICY_PATH", policy)
    monkeypatch.setattr(tool_verify.time, "sleep", lambda _s: None)
    return {"api_url": "https://api.test.invalid", "mcp_url": "https://api.test.invalid/mcp",
            "workspace_id": "11111111-1111-4111-8111-111111111111", "agent_token": "cond_agt_fixture_only"}


def _install_hooks(tool, python="/usr/bin/python3"):
    ADAPTERS[tool].root().mkdir(parents=True, exist_ok=True)
    assert lifecycle.configure_hooks(tool, python)


def _evidence(session=None, observed_at=None, decisions=("allowed", "blocked"), matched=True):
    body = {"installation": {"hook_observed_at": observed_at, "hook_event_id": "e-real"} if observed_at else None,
            "verification": None}
    if session:
        body["verification"] = {"session": session, "events": [
            {"id": f"e-{d}", "decision": d, "rule_id": C.CANARY_RULE_ID if d == "blocked" else None,
             "policy_hash": "hash16", "installation_matched": matched} for d in decisions]}
    return body


def _fake_hook(tool, block_canary=True):
    """Answers like each client's hook: canary marker blocked, anything else allowed."""
    def run(argv, input, **kwargs):
        blocked = block_canary and C.CANARY_MARKER in input
        if tool == "copilot-cli":
            out = {"permissionDecision": "deny", "permissionDecisionReason":
                   "Conduct Guard blocked this tool call. Review the Guard event for policy details."} if blocked else {}
            return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")
        if tool == "cursor":
            return subprocess.CompletedProcess(argv, 2 if blocked else 0,
                                               json.dumps({"permission": "deny" if blocked else "allow"}), "")
        return subprocess.CompletedProcess(argv, 2 if blocked else 0, "", "")
    return run


@pytest.mark.parametrize("tool", CLIENTS)
def test_hook_argv_finds_only_the_owned_pre_hook(tool, local):
    _install_hooks(tool)
    argv = tool_canary.hook_argv(tool)
    assert argv[0] == "/usr/bin/python3"
    assert "post" not in argv and not any(a.endswith("posttooluse") for a in argv)


def test_hook_argv_none_without_conduct_hook(local):
    ADAPTERS["cursor"].root().mkdir(parents=True)
    (ADAPTERS["cursor"].root() / "hooks.json").write_text(json.dumps(
        {"hooks": {"preToolUse": [{"command": "user-owned-check"}]}}))
    assert tool_canary.hook_argv("cursor") is None


def test_windows_interpreter_path_is_preserved(local, monkeypatch):
    monkeypatch.setattr(lifecycle, "os", SimpleNamespace(name="nt"))
    python = "C:\\Program Files\\Python311\\python.exe"
    _install_hooks("claude-code", python)
    assert tool_canary.hook_argv("claude-code")[:3] == [python, "-m", "conduct_cli.hooks.pretooluse"]


def test_session_shape_matches_api_reservation():
    import re
    session = tool_canary.new_session()
    assert re.fullmatch(r"c0de5afe-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", session)
    assert session != tool_canary.new_session()


@pytest.mark.parametrize("tool", CLIENTS)
def test_canaries_are_harmless_reads_with_correlation(tool, local, monkeypatch):
    seen = []

    def run(argv, input, **kwargs):
        seen.append((json.loads(input), kwargs))
        return _fake_hook(tool)(argv, input, **kwargs)
    monkeypatch.setattr(tool_canary.subprocess, "run", run)
    monkeypatch.setattr(tool_canary.shutil, "which", lambda _x: "/usr/bin/python3")  # no such path on Windows
    session = tool_canary.new_session()
    results = tool_canary.run_canaries(tool, ["/usr/bin/python3"], session)
    assert results["allow"]["passed"] and results["block"]["passed"]
    for data, kwargs in seen:
        text = json.dumps(data)
        assert session in text and C.CANARY_DIR + "/" in text  # relative path that never exists
        assert kwargs["timeout"] == C.HOOK_TIMEOUT_SECONDS
    assert C.CANARY_MARKER not in json.dumps(seen[0][0]) and C.CANARY_MARKER in json.dumps(seen[1][0])


@pytest.mark.parametrize("tool,returncode,stdout,expected", [
    ("claude-code", 0, "", "allow"), ("claude-code", 2, "[ConductGuard] x", "block"), ("codex", 1, "", "error"),
    ("copilot-cli", 0, "{}", "allow"),
    ("copilot-cli", 0, json.dumps({"permissionDecision": "deny", "permissionDecisionReason":
                                  "Conduct Guard check unavailable or timed out."}), "error"),
    ("cursor", 0, json.dumps({"permission": "allow"}), "allow"),
    ("cursor", 2, json.dumps({"permission": "deny"}), "block"),
    ("windsurf", 2, "", "block"),
])
def test_decision_protocols(tool, returncode, stdout, expected):
    assert tool_canary.decision(tool, returncode, stdout) == expected


def test_missing_interpreter_is_an_error_not_a_pass(local):
    result = tool_canary.run_hook("claude-code", ["/nonexistent/python"], {})
    assert result == {"decision": "error", "returncode": None, "detail": "hook_interpreter_missing"}


def _verify(local, monkeypatch, tool, responses, hook=None, **kw):
    calls = []

    def lookup(config, installation, device, session=None, refresh=True):
        calls.append(session)
        status, body = responses(session)
        return status, body
    monkeypatch.setattr(tool_verify, "lookup", lookup)
    monkeypatch.setattr(tool_canary.subprocess, "run", hook or _fake_hook(tool))
    monkeypatch.setattr(tool_canary.shutil, "which", lambda _x: "/usr/bin/python3")
    return tool_verify.verify(tool, local, **kw), calls


@pytest.mark.parametrize("tool", CLIENTS)
def test_verified_requires_local_and_recorded_allow_and_block(tool, local, monkeypatch):
    _install_hooks(tool)
    report, calls = _verify(local, monkeypatch, tool,
                            lambda s: ("ok", _evidence(s, observed_at="2999-01-01T00:00:00+00:00")))
    assert report["configured"]["state"] == "configured"
    assert report["observed"]["state"] == "observed"
    verified = report["verified"]
    assert verified["state"] == "verified" and report["enforcement_verified"]
    assert verified["rule_id"] == C.CANARY_RULE_ID and verified["policy_hash"] == "hash16"
    assert verified["verified_at"] in verified["proves"] and "does not show" in verified["proves"]
    assert calls[0] is None and calls[1] == verified["session"]
    saved = json.loads(Path(report["record_path"]).read_text())
    assert saved["verified"]["proves"] == verified["proves"]
    assert "Proven:" in render_verify(report)


def test_configured_without_evidence_is_not_protection(local, monkeypatch):
    _install_hooks("claude-code")
    report, _ = _verify(local, monkeypatch, "claude-code", lambda s: ("ok", _evidence(None)), run=False)
    assert report["configured"]["state"] == "configured"
    assert report["observed"]["state"] == "not_observed"
    assert report["verified"]["state"] == "not_run"
    assert not report["enforcement_verified"]
    assert "NOT verified" in render_verify(report)


@pytest.mark.parametrize("status,reason", [("denied", "denied"), ("offline", "unreachable"),
                                           ("unsupported", "upgrade")])
def test_denied_offline_and_old_api_run_no_canary(status, reason, local, monkeypatch):
    _install_hooks("codex")

    def never(*_a, **_k):
        raise AssertionError("canary must not run")
    report, calls = _verify(local, monkeypatch, "codex", lambda s: (status, {}), hook=never)
    assert report["observed"]["state"] == status
    assert report["verified"]["state"] == "not_run" and reason in report["verified"]["reason"]
    assert calls == [None]


def test_stale_observation_is_labelled(local, monkeypatch):
    _install_hooks("cursor")
    report, _ = _verify(local, monkeypatch, "cursor",
                        lambda s: ("ok", _evidence(s, observed_at="2001-01-01T00:00:00+00:00")))
    assert report["observed"]["state"] == "stale"


def test_unrecorded_or_other_installation_events_stay_unconfirmed(local, monkeypatch):
    _install_hooks("claude-code")
    report, _ = _verify(local, monkeypatch, "claude-code",
                        lambda s: ("ok", _evidence(s, matched=False)), wait=0)
    assert report["verified"]["state"] == "unconfirmed" and not report["enforcement_verified"]


def test_advisory_or_disabled_block_fails(local, monkeypatch):
    _install_hooks("claude-code")
    report, _ = _verify(local, monkeypatch, "claude-code", lambda s: ("ok", _evidence(s)),
                        hook=_fake_hook("claude-code", block_canary=False))
    assert report["verified"]["state"] == "failed"
    assert report["verified"]["local"]["block"]["decision"] == "allow"
    assert "FAILED" in render_verify(report)


def test_policy_without_canary_rule_is_unsupported(local, monkeypatch):
    from conduct_cli.hooks import base
    base.POLICY_PATH.write_text(json.dumps({"version": "v", "rules": []}))
    _install_hooks("claude-code")
    report, _ = _verify(local, monkeypatch, "claude-code", lambda s: ("ok", _evidence(s)))
    assert report["verified"]["state"] == "unsupported" and "conduct guard sync" in report["verified"]["reason"]


def test_no_hook_configured_runs_nothing(local, monkeypatch):
    ADAPTERS["claude-code"].root().mkdir(parents=True)
    report, calls = _verify(local, monkeypatch, "claude-code", lambda s: ("ok", _evidence(s)))
    assert report["configured"]["state"] == "not_configured"
    assert report["verified"]["state"] == "not_run" and calls == [None]


def test_lookup_maps_http_failures_and_refreshes_once(local, monkeypatch):
    import io
    import urllib.error
    codes = [401, 404]

    def urlopen(request, timeout):
        assert "session" not in request.full_url and timeout == C.API_TIMEOUT_SECONDS
        raise urllib.error.HTTPError(request.full_url, codes.pop(0), "x", {}, io.BytesIO(b""))
    monkeypatch.setattr(tool_verify.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(tool_verify, "_refreshed", lambda _c: True)
    monkeypatch.setattr("conduct_cli.guard_commands.shared._load_guard_config", lambda: dict(local))
    assert tool_verify.lookup(dict(local), "a" * 64, "dev")[0] == "unsupported"

    def offline(request, timeout):
        raise urllib.error.URLError("down")
    monkeypatch.setattr(tool_verify.urllib.request, "urlopen", offline)
    assert tool_verify.lookup(dict(local), "a" * 64, "dev") == ("offline", {})


def test_cli_strict_exits_nonzero_unless_verified(local, monkeypatch, capsys):
    monkeypatch.setattr(lifecycle.shared, "_require_guard_config", lambda: local)
    monkeypatch.setattr(tool_verify, "lookup", lambda *a, **k: ("offline", {}))
    ADAPTERS["codex"].root().mkdir(parents=True)
    args = SimpleNamespace(action="verify", tool="codex", project=None, canary=True, wait=0, json=True, strict=True)
    with pytest.raises(SystemExit) as exc:
        lifecycle.run(args)
    assert exc.value.code == 1
    assert json.loads(capsys.readouterr().out)["enforcement_verified"] is False


BASE_PACK = Path(__file__).resolve().parents[3] / "apps/api/app/modules/guard/skill_packs/conduct-base.json"


@pytest.mark.parametrize("tool,argv_tail", [
    ("claude-code", ["-m", "conduct_cli.hooks.pretooluse"]),
    ("copilot-cli", ["-m", "conduct_cli.hooks.copilot", "pre", "hook.py"]),
])
def test_real_hook_enforces_shipped_canary_rule(tool, argv_tail, tmp_path, monkeypatch):
    """Actual evaluator path: the shipped conduct-base rule blocks the canary, allows the benign read.
    No workspace is configured, so the hook makes no network call."""
    import sys
    if not BASE_PACK.exists():
        pytest.skip("API skill packs not present in this checkout")
    pack = json.loads(BASE_PACK.read_text())
    rule = next(r for r in pack["rules"] if r["id"] == C.CANARY_RULE_ID)
    assert pack["version"] >= C.MIN_BASE_PACK
    home = tmp_path / "home"
    (home / ".conduct").mkdir(parents=True)
    (home / ".conduct" / "policy.json").write_text(json.dumps({"version": "local-test", "rules": [
        {"rule_id": rule["id"], "match_tool": rule["match_tool"], "match_pattern": rule["match_pattern"],
         "action": rule["action"], "message": rule["message"]}]}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    results = tool_canary.run_canaries(tool, [sys.executable, *argv_tail], tool_canary.new_session())
    assert results["allow"]["decision"] == "allow"
    assert results["block"]["decision"] == "block"
