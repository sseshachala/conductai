"""Hooks stay on the CLI's own interpreter (#2687).

A hook command names an interpreter; that interpreter imports whatever
conduct-cli it has. Fake interpreters here are small scripts that print a
version, so no real Python other than the test runner is executed and nothing
touches the network or the real home directory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from conduct_cli import hook_runtime_constants as C
from conduct_cli.guard_commands import hook_runtime as runtime
from conduct_cli.guard_commands import hooks as guard_hooks
from conduct_cli.guard_commands import tool_lifecycle as lifecycle
from conduct_cli.tool_adapters import ADAPTERS

CURRENT = "0.20.1"
OLD = "0.14.19"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(lifecycle.shared, "GUARD_DIR", tmp_path / ".conduct")
    for variable in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(runtime, "running_version", lambda: CURRENT)
    return tmp_path


def fake_python(directory: Path, version: str) -> str:
    """An executable that prints ``version`` whatever its arguments are."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        path = directory / "python.cmd"
        path.write_text(f"@echo {version}\r\n" if version else "@echo.\r\n")
    else:
        path = directory / "python3"
        path.write_text(f"#!/bin/sh\necho '{version}'\n")
        path.chmod(0o755)
    return str(path)


def claude_settings(home: Path) -> Path:
    return home / ".claude" / "settings.json"


def install_claude(home: Path, python: str) -> Path:
    ADAPTERS["claude-code"].root().mkdir(parents=True, exist_ok=True)
    hook = home / ".conduct" / "hook.py"
    lifecycle.configure_hooks("claude-code", python, hook)
    path = claude_settings(home)
    document = json.loads(path.read_text())
    document["permissions"] = {"allow": ["Bash(ls)"]}
    document["hooks"]["PreToolUse"].insert(0, {"matcher": "Bash", "hooks": [
        {"type": "command", "command": "/usr/local/bin/user-hook --check"}]})
    path.write_text(json.dumps(document, indent=2))
    return path


def commands(path: Path, event: str) -> list:
    return [entry["command"] for group in json.loads(path.read_text())["hooks"][event]
            for entry in group["hooks"]]


def test_scan_reports_the_hook_interpreter_version(home):
    old = fake_python(home / "Python Tools" / "old", OLD)
    install_claude(home, old)
    found = runtime.scan(python=sys.executable)
    assert {(r.tool, r.interpreter, r.version) for r in found} == {("claude-code", old, OLD)}
    assert found[0].stale


def test_matching_version_or_same_interpreter_is_not_stale(home):
    install_claude(home, fake_python(home / "same", CURRENT))
    assert not any(r.stale for r in runtime.scan(python=sys.executable))
    install_claude(home, sys.executable)
    assert all(r.version == CURRENT and not r.stale for r in runtime.scan(python=sys.executable))


def test_missing_interpreter_or_package_is_stale(home):
    install_claude(home, str(home / "gone" / "python3"))
    assert [r.version for r in runtime.scan(python=sys.executable)] == [None]
    install_claude(home, fake_python(home / "bare", ""))
    assert [r.version for r in runtime.scan(python=sys.executable)] == [None]


def test_probe_uses_an_argv_list_and_a_timeout(home, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
    interpreter = fake_python(home / "slow", OLD)
    monkeypatch.setattr(runtime.subprocess, "run", fake_run)
    assert runtime.probe_version(interpreter) is None
    (argv, kwargs), = calls
    assert argv == [interpreter, "-c", C.PROBE_SCRIPT]
    assert kwargs["timeout"] == C.PROBE_TIMEOUT_SEC and "shell" not in kwargs


def test_probe_ignores_unexpected_output(home):
    assert runtime.probe_version(fake_python(home / "noisy", "not a version")) is None


def test_reconcile_moves_hooks_and_keeps_everything_else(home, capsys):
    old = fake_python(home / "Python Tools" / "old", OLD)
    path = install_claude(home, old)
    before = runtime.scan(python=sys.executable)
    stale = runtime.reconcile(before, python=sys.executable)
    assert [r.interpreter for r in stale] == [old]
    out = capsys.readouterr().out
    assert f"Claude Code hook runtime: {old} (conduct-cli {OLD}) -> {sys.executable} (conduct-cli {CURRENT})" in out

    document = json.loads(path.read_text())
    assert document["permissions"] == {"allow": ["Bash(ls)"]}
    pre = commands(path, "PreToolUse")
    assert pre[0] == "/usr/local/bin/user-hook --check"
    assert lifecycle._split_command(pre[1]) == [sys.executable, str(home / ".conduct" / "hook.py")]
    assert document["hooks"]["PreToolUse"][1]["hooks"][0]["timeout"] == 300
    assert all(lifecycle._split_command(c)[0] == sys.executable
               for event in ("PostToolUse", "SessionStart", "Stop", "SessionEnd") for c in commands(path, event))
    assert not runtime.reconcile(python=sys.executable)
    assert not any(r.stale for r in runtime.scan(python=sys.executable))


def test_reconcile_rewrites_copilot_exec_and_windsurf_powershell(home):
    old = fake_python(home / "old", OLD)
    for tool in ("copilot-cli", "windsurf", "cursor", "codex"):
        ADAPTERS[tool].root().mkdir(parents=True, exist_ok=True)
        lifecycle.configure_hooks(tool, old, home / ".conduct" / "hook.py")
    assert {r.tool for r in runtime.scan(python=sys.executable) if r.stale} == {
        "copilot-cli", "windsurf", "cursor", "codex"}
    runtime.reconcile(python=sys.executable)
    copilot = json.loads(lifecycle.hook_config_path("copilot-cli").read_text())["hooks"]
    assert {entry["exec"] for entries in copilot.values() for entry in entries} == {sys.executable}
    windsurf = json.loads(lifecycle.hook_config_path("windsurf").read_text())["hooks"]
    for entries in windsurf.values():
        for entry in entries:
            assert lifecycle._split_command(entry["command"])[0] == sys.executable
            assert entry["powershell"].startswith("& '" + sys.executable.replace("'", "''") + "'")
    assert not any(r.stale for r in runtime.scan(python=sys.executable))


def test_unowned_entries_are_never_retargeted(home):
    ADAPTERS["cursor"].root().mkdir(parents=True)
    path = lifecycle.hook_config_path("cursor")
    user = {"hooks": {"preToolUse": [{"command": "/opt/python3 -m someone.else pre"}]}}
    path.write_text(json.dumps(user))
    assert runtime.scan(python=sys.executable) == []
    assert not runtime.retarget("cursor", sys.executable)
    assert json.loads(path.read_text()) == user


def test_status_names_the_mismatch_and_the_fix(home):
    old = fake_python(home / "Python Tools" / "old", OLD)
    install_claude(home, old)
    text = "\n".join(runtime.status_lines(python=sys.executable))
    assert f"Claude Code runs {old} with conduct-cli {OLD}; this CLI is {CURRENT}" in text
    assert f"Fix: {C.FIX_COMMAND}" in text
    assert lifecycle._command([old, "-m", "pip", "install", "--upgrade", f"conduct-cli=={CURRENT}"]) in text
    runtime.reconcile(python=sys.executable)
    assert runtime.status_lines(python=sys.executable) == [f"Hook runtime:   conduct-cli {CURRENT} in every hook"]


def test_status_without_hooks(home):
    assert runtime.status_lines(python=sys.executable) == ["Hook runtime:   no Conduct hooks installed"]


def test_hooks_are_written_with_the_running_interpreter():
    assert guard_hooks._best_python() == sys.executable


def test_session_hooks_do_not_duplicate_across_interpreters(home, monkeypatch):
    old = fake_python(home / "old", OLD)
    ADAPTERS["claude-code"].root().mkdir(parents=True)
    (home / ".conduct").mkdir()
    monkeypatch.setattr(guard_hooks, "_best_python", lambda: old)
    guard_hooks._install_session_hooks()
    monkeypatch.setattr(guard_hooks, "_best_python", lambda: sys.executable)
    guard_hooks._install_session_hooks()
    runtime.reconcile(python=sys.executable)
    path = claude_settings(home)
    for event in ("PreCompact", "SessionStart"):
        assert [lifecycle._split_command(c)[0] for c in commands(path, event)] == [sys.executable]


# ── ~/.conduct/hook.py warns when its runtime is older than its writer ──────

def fake_package(root: Path, version: str) -> Path:
    """A conduct_cli whose pre-tool hook exits at once, plus its dist-info."""
    hooks = root / "conduct_cli" / "hooks"
    hooks.mkdir(parents=True)
    (root / "conduct_cli" / "__init__.py").write_text("")
    (hooks / "__init__.py").write_text("")
    (hooks / "pretooluse.py").write_text("def main():\n    raise SystemExit(0)\n")
    info = root / f"conduct_cli-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: conduct-cli\nVersion: {version}\n")
    return root


def run_hook(hook: Path, home: Path, pythonpath: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(pythonpath), "HOME": str(home), "USERPROFILE": str(home),
           "PYTHONNOUSERSITE": "1"}
    return subprocess.run([sys.executable, str(hook)], input="{}", capture_output=True, text=True,
                          env=env, cwd=str(home), timeout=60)


@pytest.mark.parametrize("installed,warned", [(OLD, True), (CURRENT, False), ("0.21.0", False)])
def test_hook_launcher_warns_on_older_runtime(home, installed, warned):
    hook = home / ".conduct" / "hook.py"
    guard_hooks._write_hook(hook)
    assert f"_WRITER = '{CURRENT}'" in hook.read_text()
    result = run_hook(hook, home, fake_package(home / "site", installed))
    assert result.returncode == 0, result.stderr
    message = f"[ConductGuard] hook runtime is conduct-cli {installed} but setup wrote {CURRENT}; run: conduct guard sync"
    assert (message in result.stderr) is warned


@pytest.mark.parametrize("fail_mode,code", [(None, 2), ("fail_closed", 2), ("fail_open", 0)])
def test_hook_launcher_without_conduct_cli_follows_fail_mode(home, fail_mode, code):
    """#2686: a launcher that cannot import conduct-cli used to allow every call."""
    hook = home / ".conduct" / "hook.py"
    guard_hooks._write_hook(hook)
    if fail_mode:
        (home / ".conduct" / "config.json").write_text(json.dumps({"fail_mode": fail_mode}))
    empty = home / "empty"
    empty.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run([sys.executable, "-S", str(hook)], input="{}", capture_output=True, text=True,
                            env={**env, "HOME": str(home), "USERPROFILE": str(home)}, cwd=str(empty), timeout=60)
    assert result.returncode == code
    assert "conduct-cli is not installed for" in result.stderr and C.FIX_COMMAND in result.stderr
    assert ("blocked (fail-closed)" in result.stderr) is (code == 2)


def test_hook_launcher_post_and_drain_still_exit_0_without_conduct_cli(home):
    hook = home / ".conduct" / "hook.py"
    guard_hooks._write_hook(hook)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run([sys.executable, "-S", str(hook), "post"], input="{}", capture_output=True, text=True,
                            env={**env, "HOME": str(home), "USERPROFILE": str(home)}, timeout=60)
    assert result.returncode == 0


def test_hook_launcher_blocks_on_unexpected_hook_error(home):
    """#2686: an exception escaping the hook exits 1, which Claude Code does not
    treat as a block. The launcher turns it into the fail-mode decision."""
    hook = home / ".conduct" / "hook.py"
    guard_hooks._write_hook(hook)
    site = fake_package(home / "site", CURRENT)
    (site / "conduct_cli" / "hooks" / "pretooluse.py").write_text("def main():\n    raise KeyError('x')\n")
    result = run_hook(hook, home, site)
    assert result.returncode == 2
    assert "hook error (KeyError)" in result.stderr
