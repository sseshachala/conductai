"""`conduct guard tool setup|remove --dry-run`, backups and safe removal (#2696)."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from conduct_cli.guard_commands import tool_lifecycle as lifecycle
from conduct_cli.guard_commands.tool_report import redact
from conduct_cli.tool_adapters import ADAPTERS
from conduct_cli.tool_config import backup_changes, edit_document, preview_changes

CLIENTS = ["claude-code", "codex", "copilot-cli", "cursor", "windsurf"]


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(lifecycle.shared, "GUARD_DIR", tmp_path / ".conduct")
    for variable in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(variable, raising=False)
    config = {"api_url": "https://api.test.invalid", "mcp_url": "https://api.test.invalid/mcp",
              "workspace_id": "fixture-workspace", "agent_token": "cond_agt_fixture_only"}
    monkeypatch.setattr(lifecycle.shared, "_require_guard_config", lambda: config)
    monkeypatch.setattr("conduct_cli.guard_commands.hooks._best_python", lambda: "/usr/bin/python3")
    return config


def _args(action, tool, **kw):
    return SimpleNamespace(action=action, tool=tool, project=None, **kw)


def _snapshot(root):
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("tool", CLIENTS)
def test_dry_run_writes_nothing_and_shows_redacted_diff(tool, local, tmp_path, capsys):
    ADAPTERS[tool].root().mkdir(parents=True)
    before = _snapshot(tmp_path)
    lifecycle.run(_args("setup", tool, dry_run=True))
    out = capsys.readouterr().out
    assert _snapshot(tmp_path) == before  # no config, state, lock or backup files
    assert "Nothing was written" in out and "(planned)" in out
    assert "cond_agt_fixture_only" not in out
    assert not lifecycle.disabled(tool)


def test_preview_chains_edits_to_the_same_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"keep": 1}')
    with preview_changes() as changes:
        with edit_document(path) as document:
            document["a"] = 1
        with edit_document(path) as document:
            document["b"] = 2
    assert json.loads(changes[str(path)]["after"]) == {"keep": 1, "a": 1, "b": 2}
    assert changes[str(path)]["before"] == '{"keep": 1}'
    assert path.read_text() == '{"keep": 1}'


def test_backup_copies_each_file_once_before_first_change(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    path = tmp_path / "config.json"
    path.write_text('{"user": true}')
    created = tmp_path / "new.json"
    with backup_changes(tmp_path / "backups" / "b1") as backups:
        for value in (1, 2):
            with edit_document(path) as document:
                document["conduct"] = value
        with edit_document(created) as document:
            document["x"] = 1
    copy = Path(backups[str(path)])
    assert copy.read_text() == '{"user": true}'
    assert backups[str(created)] is None
    assert json.loads((copy.parent / "manifest.json").read_text()) == backups
    if hasattr(copy, "stat") and __import__("os").name != "nt":
        assert copy.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("tool", CLIENTS)
def test_setup_then_remove_preserves_unowned_entries_with_backups(tool, local, capsys):
    root = ADAPTERS[tool].root()
    root.mkdir(parents=True)
    lifecycle.run(_args("setup", tool))
    assert "conduct guard tool verify --tool" in capsys.readouterr().out
    user = next(source for source in ADAPTERS[tool].mcp_sources() if source.scope == "user")
    with edit_document(user.path) as document:
        document.setdefault(user.key, {})["third-party"] = {"command": "never-run"}
    hook_file = root / ("settings.json" if tool == "claude-code" else
                        "hooks/conduct-guard.json" if tool == "copilot-cli" else "hooks.json")
    hooks = json.loads(hook_file.read_text())
    event = next(iter(hooks["hooks"]))
    own = {"type": "command", "command": "user-command"}
    hooks["hooks"][event].append(own if tool in {"cursor", "windsurf", "copilot-cli"} else {"hooks": [own]})
    hook_file.write_text(json.dumps(hooks, indent=2) + "\n")

    lifecycle.run(_args("remove", tool, dry_run=True))
    preview = capsys.readouterr().out
    assert "Nothing was written" in preview
    assert not any(line.startswith("-") and ("user-command" in line or "never-run" in line)
                   for line in preview.splitlines())

    lifecycle.run(_args("remove", tool))
    out = capsys.readouterr().out
    assert "Previous versions of the changed files:" in out
    with edit_document(user.path) as document:
        assert document[user.key] == {"third-party": {"command": "never-run"}}
    remaining = json.loads(hook_file.read_text())["hooks"]
    assert remaining[event] == [own if tool in {"cursor", "windsurf", "copilot-cli"} else {"hooks": [own]}]
    assert not any(lifecycle.owned_hook(entry, tool)
                   for groups in remaining.values() for group in groups
                   for entry in (group.get("hooks", [group]) if tool in {"claude-code", "codex"} else [group]))


def test_redaction_covers_tokens_headers_and_toml():
    text = ('{"Authorization": "Bearer cond_agt_abc", "api_key": "sk-1"}\n'
            'env_key = "CONDUCT_GATEWAY_TOKEN"\ntoken = "secret-value"')
    out = redact(text)
    assert "cond_agt_abc" not in out and "sk-1" not in out and "secret-value" not in out
