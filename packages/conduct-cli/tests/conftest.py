"""Ensure local src/ takes precedence over any installed conduct_cli package."""
import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

# Force-reload conduct_cli.guard from local src if installed version was cached
import importlib
for mod in list(sys.modules):
    if mod.startswith("conduct_cli"):
        del sys.modules[mod]

import pytest


@pytest.fixture(autouse=True)
def _no_real_claude_config(monkeypatch):
    # guard sync edits $CLAUDE_CONFIG_DIR/.claude.json; never let a developer's real one leak in.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


@pytest.fixture(autouse=True)
def _no_real_token_propagation(monkeypatch):
    # Token rotation rewrites client configs under $HOME; tests opt in with their own paths.
    from conduct_cli import token_propagation
    monkeypatch.setattr(token_propagation, "_candidate_paths", lambda: [])


@pytest.fixture(autouse=True)
def _isolated_revocation_marker(tmp_path, monkeypatch):
    from conduct_cli import revocation
    monkeypatch.setattr(revocation, "MARKER_PATH", tmp_path / "identity-revoked.json")


# ── Never touch the developer's real ~/.conduct (2026-12-16) ─────────────────
# A test that patched hooks.base.CONFIG_PATH but not a module that had imported
# the name overwrote a developer's real ~/.conduct/config.json. Every module-level
# CONFIG_PATH now points into tmp_path unless a test patches its own, and the
# session fails if the real file changes.
_REAL_CONFIG = Path.home() / ".conduct" / "config.json"
_CONFIG_PATH_MODULES = (
    "conduct_cli.hooks.base",
    "conduct_cli.hooks.pretooluse",
    "conduct_cli.guard_commands.shared",
    "conduct_cli.commands.shared",
)


def _real_config_fingerprint():
    try:
        return _REAL_CONFIG.read_bytes()
    except OSError:
        return None


@pytest.fixture(autouse=True)
def _isolated_conduct_config(tmp_path_factory, monkeypatch):
    # Own directory: some tests use tmp_path as a fake HOME that must stay empty.
    fake = tmp_path_factory.mktemp("conduct-home") / "config.json"
    for name in _CONFIG_PATH_MODULES:
        module = importlib.import_module(name)
        if getattr(module, "CONFIG_PATH", None) == _REAL_CONFIG:
            monkeypatch.setattr(module, "CONFIG_PATH", fake)


@pytest.fixture(autouse=True, scope="session")
def _real_conduct_config_untouched():
    before = _real_config_fingerprint()
    yield
    assert _real_config_fingerprint() == before, (
        f"the test session modified {_REAL_CONFIG}; a test wrote outside tmp_path"
    )


@pytest.fixture(autouse=True)
def _no_real_claude_key_helper(monkeypatch):
    # The env writer would edit the real ~/.claude/settings.json; tests opt in.
    from conduct_cli.guard_commands import claude_key_helper
    monkeypatch.setattr(claude_key_helper, "ensure_helper", lambda: False)
