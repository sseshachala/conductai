"""Regression tests through `python -m conduct_cli.main` for guard tool setup/remove,
mcp harden and mcp install. Every run uses a scratch HOME; nothing reaches a network."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
CONFIG = {"api_url": "https://api.test.invalid", "mcp_url": "https://api.test.invalid/mcp",
          "workspace_id": "fixture-workspace", "agent_token": "cond_agt_fixture_only"}


def _run(home, *argv, path=None):
    env = {key: value for key, value in os.environ.items()
           if key not in {"CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR", "CONDUCT_API_URL"}}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(SRC), NO_COLOR="1",
               PYTHONIOENCODING="utf-8")
    if path is not None:
        env["PATH"] = path
    return subprocess.run([sys.executable, "-m", "conduct_cli.main", *argv], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".conduct").mkdir()
    (tmp_path / ".conduct" / "config.json").write_text(json.dumps(CONFIG))
    return tmp_path


def _locks(root):
    return sorted(p.name for p in root.rglob("*.refresh.lock"))


def test_setup_for_missing_client_folder_reports_not_installed_and_writes_nothing(home):
    for extra in ((), ("--dry-run",)):
        result = _run(home, "guard", "tool", "setup", "--tool", "cursor", *extra)
        assert result.returncode == 1
        assert "configured" not in result.stdout
        assert "cursor: not installed" in result.stderr and "nothing written" in result.stderr
    assert not (home / ".cursor").exists()
    assert sorted(p.name for p in (home / ".conduct").iterdir()) == ["config.json"]


def test_remove_restores_user_config_and_leaves_no_lock_files(home):
    cursor = home / ".cursor"
    cursor.mkdir()
    (cursor / "mcp.json").write_text(json.dumps({"theme": "dark"}))
    assert _run(home, "guard", "tool", "setup", "--tool", "cursor").returncode == 0
    assert "conduct" in json.loads((cursor / "mcp.json").read_text())["mcpServers"]
    assert _locks(cursor) == []

    (cursor / "hooks.refresh.lock").write_text("0")  # left by an earlier version
    assert _run(home, "guard", "tool", "remove", "--tool", "cursor").returncode == 0
    assert json.loads((cursor / "mcp.json").read_text()) == {"theme": "dark"}
    assert "hooks" not in json.loads((cursor / "hooks.json").read_text())
    assert _locks(home) == []


def test_remove_keeps_other_servers_and_user_keys(home):
    cursor = home / ".cursor"
    cursor.mkdir()
    before = {"theme": "dark", "mcpServers": {"third-party": {"command": "never-run"}}}
    (cursor / "mcp.json").write_text(json.dumps(before))
    assert _run(home, "guard", "tool", "setup", "--tool", "cursor").returncode == 0
    assert _run(home, "guard", "tool", "remove", "--tool", "cursor").returncode == 0
    assert json.loads((cursor / "mcp.json").read_text()) == before


def test_remove_keeps_an_empty_server_map_the_user_had(home):
    claude = home / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text(json.dumps({"mcpServers": {}, "model": "x"}))
    assert _run(home, "guard", "tool", "setup", "--tool", "claude-code").returncode == 0
    assert _run(home, "guard", "tool", "remove", "--tool", "claude-code").returncode == 0
    assert json.loads((claude / "settings.json").read_text()) == {"mcpServers": {}, "model": "x"}
    assert "mcpServers" not in json.loads((home / ".claude.json").read_text())


def test_mcp_harden_without_sign_in_says_to_log_in(tmp_path):
    result = _run(tmp_path, "mcp", "harden")
    assert result.returncode == 1
    assert "sign-in" in result.stderr and "conduct login" in result.stderr
    assert "migration_unavailable" not in result.stderr


def test_mcp_install_help_names_no_retired_command(home):
    result = _run(home, "mcp", "--help")
    assert result.returncode == 0
    assert "conduct-mcp" not in result.stdout


def test_mcp_install_and_setup_write_claude_code_to_the_same_file(home, tmp_path_factory):
    bin_dir = tmp_path_factory.mktemp("bin")
    # Only checked for presence, never executed. Windows PATH lookup needs an extension.
    npx = bin_dir / ("npx.cmd" if os.name == "nt" else "npx")
    npx.write_text("#!/bin/sh\nexit 1\n")
    npx.chmod(0o700)
    (home / ".claude").mkdir()
    result = _run(home, "mcp", "install", path=f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    assert result.returncode == 0, result.stderr
    assert "Claude Code" in result.stdout
    assert not (home / ".claude" / "settings.json").exists()
    installed = json.loads((home / ".claude.json").read_text())["mcpServers"]["conduct"]

    assert _run(home, "guard", "tool", "setup", "--tool", "claude-code").returncode == 0
    assert json.loads((home / ".claude.json").read_text())["mcpServers"]["conduct"] == installed
    assert not (home / ".claude" / "settings.json").read_text().count("mcpServers")


def test_changelog_names_only_real_guard_commands():
    changelog = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "conduct guard setup" not in changelog


def test_discarded_lock_still_serializes_a_waiter(tmp_path):
    import threading
    from conduct_cli.credential_lock import credential_lock
    config = tmp_path / "mcp.json"
    lock = tmp_path / "mcp.refresh.lock"
    held, waiter_in = threading.Event(), threading.Event()
    order = []

    def waiter():
        held.wait()
        with credential_lock(config, timeout=5):
            order.append("waiter")
            assert lock.exists()  # holds the live file, not the unlinked one
            waiter_in.set()

    thread = threading.Thread(target=waiter)
    thread.start()
    with credential_lock(config, discard=True):
        held.set()
        assert not waiter_in.wait(0.3)
        order.append("holder")
    thread.join(5)
    assert order == ["holder", "waiter"]


def test_console_that_cannot_show_a_symbol_does_not_crash(monkeypatch):
    """Windows consoles default to cp1252; the CLI's warning symbols must not crash it."""
    import io
    from conduct_cli import main as entry

    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", console)
    entry._tolerate_unencodable_output()
    print("⚠ npx not on PATH")
    console.flush()
    assert buffer.getvalue() == b"? npx not on PATH" + os.linesep.encode()
