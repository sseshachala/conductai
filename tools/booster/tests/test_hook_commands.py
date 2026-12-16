"""Hook commands must work outside git repositories and never block Claude Code.

booster <= 0.8.1 resolved the project with `git rev-parse --show-toplevel`.
Outside a git repository the script path became /.claude/hooks/..., python
exited 2, and Claude Code treats exit 2 from a UserPromptSubmit hook as
"block this prompt", so every prompt was refused.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from booster.hook_scripts import (
    HOOK_SCRIPT_NAMES,
    _LEGACY_HOOK_COMMAND,
    hook_command,
    is_booster_hook_command,
)
from booster.install_files import _install_hook, _remove_hook


def run_hook(command: str, *, cwd: Path, project: Path | None, payload: dict) -> int:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    # Keep git from finding any enclosing repository.
    env["GIT_CEILING_DIRECTORIES"] = str(cwd.parent)
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    result = subprocess.run(
        ["sh", "-c", command.removeprefix("sh -c '").removesuffix("'")],
        input=json.dumps(payload), text=True, capture_output=True, cwd=cwd, env=env, timeout=30,
    )
    return result.returncode


def settings(root: Path) -> dict:
    return json.loads((root / ".claude" / "settings.json").read_text())


def commands(root: Path) -> list[str]:
    return [e["command"] for groups in settings(root)["hooks"].values() for g in groups for e in g["hooks"]]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "not-a-repo"
    root.mkdir()
    _install_hook(root)
    return root


@pytest.mark.parametrize("script,payload", [
    ("booster-route.py", {"message": "are you ok, can you help me with this", "hook_event_name": "UserPromptSubmit"}),
    ("booster-gate.py", {"tool_input": {"file_path": "missing.py"}}),
    ("booster-grep-nudge.py", {"tool_input": {"pattern": "find the thing"}}),
    ("booster-agent-inject.py", {"tool_input": {"prompt": "do work"}}),
])
def test_hooks_run_outside_a_git_repository(project, script, payload):
    assert hook_command(script) in commands(project)
    elsewhere = project.parent / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    assert run_hook(hook_command(script), cwd=elsewhere, project=project, payload=payload) == 0


def test_hooks_fall_back_to_working_directory(project):
    assert run_hook(hook_command("booster-route.py"), cwd=project, project=None,
                    payload={"message": "hello there friend"}) == 0


def test_missing_hook_script_never_blocks(project):
    (project / ".claude" / "hooks" / "booster-route.py").unlink()
    assert run_hook(hook_command("booster-route.py"), cwd=project, project=project, payload={"message": "hi"}) == 0


def test_legacy_command_was_the_blocking_bug(project):
    # Guard the regression this file exists for: the old form exits 2 here.
    legacy = _LEGACY_HOOK_COMMAND % "booster-route.py"
    assert run_hook(legacy, cwd=project, project=project, payload={"message": "hi"}) == 2


def test_reinstall_replaces_legacy_commands_without_duplicates(tmp_path):
    root = tmp_path / "upgrade"
    (root / ".claude").mkdir(parents=True)
    user_hook = {"type": "command", "command": "echo mine"}
    legacy = {
        "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": _LEGACY_HOOK_COMMAND % "booster-gate.py"}]},
                       {"matcher": "Bash", "hooks": [user_hook]}],
        "UserPromptSubmit": [{"hooks": [{"type": "command", "command": _LEGACY_HOOK_COMMAND % "booster-route.py"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": _LEGACY_HOOK_COMMAND % "booster-stop.py"}]}],
    }
    (root / ".claude" / "settings.json").write_text(json.dumps({"hooks": legacy}))
    _install_hook(root)
    _install_hook(root)
    found = commands(root)
    assert not any("git rev-parse" in c for c in found)
    for name in HOOK_SCRIPT_NAMES:
        assert found.count(hook_command(name)) == 1
    assert "echo mine" in found
    assert all(g["hooks"] for groups in settings(root)["hooks"].values() for g in groups)


def test_remove_clears_current_and_legacy_commands_only(project):
    data = settings(project)
    data["hooks"]["UserPromptSubmit"].append(
        {"hooks": [{"type": "command", "command": _LEGACY_HOOK_COMMAND % "booster-route.py"}]})
    data["hooks"]["UserPromptSubmit"].append({"hooks": [{"type": "command", "command": "echo mine"}]})
    (project / ".claude" / "settings.json").write_text(json.dumps(data))
    _remove_hook(project)
    remaining = commands(project)
    assert not any(is_booster_hook_command(c) for c in remaining)
    assert remaining == ["echo mine"]
