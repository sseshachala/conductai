"""_match_policy applies ``match_ai_tool`` when the caller's client is known (#2830).

Before the fix a PEP-less call ignored ``match_ai_tool``, so chat-surface rules
(``surface-chat-no-write`` / ``-no-bash``) blocked Write/shell for every client.
Semantics mirror the CLI hook evaluator (substring, case-insensitive, comma
list). ``ai_tool=None`` keeps the legacy surface-agnostic behaviour so no rule
silently stops applying for callers that cannot name their client.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.guard.routers.mcp_helpers import _match_policy, ai_tool_matches

_BASE_PACK = Path(__file__).resolve().parents[2] / "app/modules/guard/skill_packs/conduct-base.json"
_RULES = [
    dict(r, rule_id=r["id"])
    for r in json.loads(_BASE_PACK.read_text())["rules"]
    if r["id"] in {"surface-chat-no-write", "surface-chat-no-bash", "surface-unknown-block-exec"}
]
_WRITE = {"file_path": "/work/app/x.py", "content": "x = 1\n"}
_SHELL = {"command": "ls"}


def _hit(tool, inp, ai_tool):
    r = _match_policy(tool, inp, _RULES, gate="action", ai_tool=ai_tool)
    return r["rule_id"] if r else None


@pytest.mark.parametrize("client", ["claude-ai", "claude-desktop", "openai-chatgpt", "Claude-Desktop"])
def test_chat_surface_rule_applies_to_matching_client(client):
    assert _hit("Write", _WRITE, client) == "surface-chat-no-write"
    assert _hit("Bash", _SHELL, client) == "surface-chat-no-bash"


@pytest.mark.parametrize("client", ["claude-code", "codex-cli", "cursor", "windsurf"])
def test_chat_surface_rule_skips_other_clients(client):
    assert _hit("Write", _WRITE, client) is None
    assert _hit("Bash", _SHELL, client) is None


def test_server_detected_underscore_names_still_match():
    assert _hit("Write", _WRITE, "claude_desktop") == "surface-chat-no-write"


def test_unknown_ai_tool_only_matches_unknown_rule():
    assert _hit("Write", _WRITE, "unknown") is None
    assert _hit("Bash", _SHELL, "unknown") == "surface-unknown-block-exec"


def test_empty_ai_tool_matches_no_surface_rule_like_cli():
    assert _hit("Write", _WRITE, "") is None
    assert _hit("Bash", _SHELL, "") is None


def test_missing_ai_tool_keeps_legacy_surface_agnostic_behaviour():
    assert _hit("Write", _WRITE, None) == "surface-chat-no-write"
    assert _hit("Bash", _SHELL, None) in {"surface-chat-no-bash", "surface-unknown-block-exec"}


def test_rules_without_match_ai_tool_unaffected():
    rule = {"rule_id": "any", "match_tool": "shell", "action": "block", "gates": ["action"]}
    for client in ("claude-code", "", None, "unknown"):
        assert _match_policy("Bash", _SHELL, [rule], ai_tool=client)["rule_id"] == "any"


def test_ai_tool_matches_accepts_list_values():
    assert ai_tool_matches(["claude-ai", "cursor"], "cursor")
    assert not ai_tool_matches(["claude-ai"], "cursor")


@pytest.mark.parametrize("client", ["claude-ai", "claude-desktop", "claude-code", "codex-cli", "cursor", "unknown", ""])
@pytest.mark.parametrize("tool,inp", [("Write", _WRITE), ("Bash", _SHELL)])
def test_parity_with_cli_hook_evaluator(monkeypatch, client, tool, inp):
    cli_policy = pytest.importorskip("conduct_cli.guard_commands.policy")
    monkeypatch.setattr(cli_policy, "_load_policy", lambda *a, **k: {"rules": _RULES})
    _rule, action, rule_id, _msg = cli_policy._check_policy(tool, inp, ai_tool=client)
    server = _match_policy(tool, inp, _RULES, gate="action", ai_tool=client)
    assert (server["rule_id"] if server else None) == rule_id
    assert (server["action"] if server else "allow") == action
