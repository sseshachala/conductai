"""Claude Code apiKeyHelper: long sessions follow Conduct token refreshes."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conduct_cli import hook_runtime_constants as HR
from conduct_cli.guard_commands import claude_key_helper, gateway
from conduct_cli.hooks import api_key_helper, base, session_start

# Captured at import, before conftest's autouse stub replaces it per test.
REAL_ENSURE_HELPER = claude_key_helper.ensure_helper


def _in(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


# ── helper output ───────────────────────────────────────────────────────────

def _config(monkeypatch, cfg: dict, refreshed: dict | None = None):
    state = {"cfg": dict(cfg), "refreshes": 0}

    def refresh(_snapshot):
        state["refreshes"] += 1
        state["cfg"] = dict(refreshed or {})
        return True

    monkeypatch.setattr(base, "load_config", lambda: dict(state["cfg"]))
    from conduct_cli.commands import auth
    monkeypatch.setattr(auth, "_refresh_agent_token", refresh)
    return state


def test_prints_only_the_current_token(monkeypatch, capsys):
    state = _config(monkeypatch, {"agent_token": "cond_agt_live", "refresh_token": "r", "token_expires_at": _in(60)})
    assert api_key_helper.main() == 0
    out = capsys.readouterr()
    assert out.out == "cond_agt_live" and out.err == ""
    assert state["refreshes"] == 0


@pytest.mark.parametrize("expires", [_in(2), _in(-30), "not-a-date"])
def test_refreshes_an_expiring_token_first(monkeypatch, capsys, expires):
    state = _config(
        monkeypatch,
        {"agent_token": "cond_agt_old", "refresh_token": "r", "token_expires_at": expires},
        refreshed={"agent_token": "cond_agt_new", "refresh_token": "r2", "token_expires_at": _in(480)},
    )
    assert api_key_helper.main() == 0
    assert capsys.readouterr().out == "cond_agt_new"
    assert state["refreshes"] == 1


def test_without_a_refresh_token_prints_what_it_has(monkeypatch, capsys):
    _config(monkeypatch, {"agent_token": "cond_agt_old", "token_expires_at": _in(-30)})
    assert api_key_helper.main() == 0
    assert capsys.readouterr().out == "cond_agt_old"


def test_no_session_fails_with_a_login_hint_and_empty_stdout(monkeypatch, capsys):
    _config(monkeypatch, {})
    assert api_key_helper.main() == 1
    out = capsys.readouterr()
    assert out.out == "" and "conduct login" in out.err


# ── settings install ────────────────────────────────────────────────────────

@pytest.fixture
def claude_root(tmp_path, monkeypatch):
    root = tmp_path / ".claude"
    root.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    from conduct_cli.tool_adapters import ADAPTERS
    monkeypatch.setattr(type(ADAPTERS["claude-code"]), "root", lambda self: root)
    from conduct_cli.guard_commands import hooks
    monkeypatch.setattr(hooks, "_best_python", lambda: "/usr/bin/python3")
    return root


def _settings(root):
    return json.loads((root / "settings.json").read_text())


def test_installs_helper_and_keeps_other_settings(claude_root):
    (claude_root / "settings.json").write_text(json.dumps({"hooks": {"Stop": []}, "model": "opus"}))
    assert REAL_ENSURE_HELPER() is True
    settings = _settings(claude_root)
    assert settings[HR.API_KEY_HELPER_SETTING] == f"/usr/bin/python3 -m {HR.API_KEY_HELPER_MODULE}"
    assert settings["model"] == "opus" and settings["hooks"] == {"Stop": []}
    assert REAL_ENSURE_HELPER() is True  # idempotent


def test_never_replaces_a_users_own_helper(claude_root):
    (claude_root / "settings.json").write_text(json.dumps({"apiKeyHelper": "~/bin/my-vault-key"}))
    assert REAL_ENSURE_HELPER() is False
    assert _settings(claude_root)["apiKeyHelper"] == "~/bin/my-vault-key"


def test_skips_when_claude_code_is_absent(tmp_path, monkeypatch):
    from conduct_cli.tool_adapters import ADAPTERS
    monkeypatch.setattr(type(ADAPTERS["claude-code"]), "root", lambda self: tmp_path / "missing")
    assert REAL_ENSURE_HELPER() is False
    assert not (tmp_path / "missing").exists()


# ── env file ────────────────────────────────────────────────────────────────

@pytest.mark.skipif(sys.platform == "win32", reason="posix env file")
@pytest.mark.parametrize("helper", [True, False])
def test_env_file_always_exports_the_key(tmp_path, monkeypatch, helper):
    """Sync no longer installs apiKeyHelper (0.21.2); the env key stays."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setattr(gateway, "CONDUCT_DIR", tmp_path / ".conduct")
    monkeypatch.setattr(gateway, "PROXY_ENV_FILE", tmp_path / ".conduct" / "env")
    monkeypatch.setattr(claude_key_helper, "ensure_helper", lambda: helper)
    monkeypatch.setattr(gateway, "_approve_claude_api_key", lambda _t: False)
    gateway._write_proxy_env("cond_agt_tok", "https://gw.example.test")
    env = (tmp_path / ".conduct" / "env").read_text()
    assert 'ANTHROPIC_BASE_URL="https://gw.example.test/anthropic"' in env
    assert 'export ANTHROPIC_API_KEY="cond_agt_tok"' in env
    assert "unset ANTHROPIC_API_KEY" not in env
    assert 'export OPENAI_API_KEY="cond_agt_tok"' in env  # other tools unchanged


# ── session start check ─────────────────────────────────────────────────────

@pytest.mark.parametrize("cfg,warns", [
    ({"agent_token": "cond_agt_x", "refresh_token": "r", "token_expires_at": _in(-30)}, False),
    ({"agent_token": "cond_agt_x", "token_expires_at": _in(-30)}, True),
    ({}, True),
])
def test_session_start_in_helper_mode(tmp_path, monkeypatch, capsys, cfg, warns):
    env_path = tmp_path / "env"
    env_path.write_text('export ANTHROPIC_BASE_URL="https://gw/anthropic"\nunset ANTHROPIC_API_KEY\n')
    monkeypatch.setattr(session_start, "CONDUCT_ENV_PATH", env_path)
    monkeypatch.setattr(session_start, "load_config", lambda: cfg)
    monkeypatch.setattr(session_start, "post_event", lambda *a, **k: None)
    session_start._check_proxy_token()
    assert ("ConductGuard" in capsys.readouterr().out) is warns
