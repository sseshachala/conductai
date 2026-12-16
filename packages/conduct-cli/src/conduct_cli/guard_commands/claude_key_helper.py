"""Point Claude Code's ``apiKeyHelper`` at the Conduct token helper.

``ANTHROPIC_API_KEY`` outranks ``apiKeyHelper`` in Claude Code, so the managed
env file only drops its ``ANTHROPIC_API_KEY`` export when this succeeds. A
helper the user configured is never replaced.
"""
from __future__ import annotations

from conduct_cli import hook_runtime_constants as HR


def helper_command(python: str) -> str:
    from .tool_lifecycle import _command
    return _command([python, "-m", HR.API_KEY_HELPER_MODULE])


def ensure_helper() -> bool:
    """Install or refresh the helper. True when Claude Code will use it."""
    from conduct_cli.tool_adapters import ADAPTERS
    from conduct_cli.tool_config import edit_document
    from .hooks import _best_python
    from .tool_lifecycle import disabled
    if disabled("claude-code"):
        return False
    root = ADAPTERS["claude-code"].root()
    if not root.is_dir():
        return False
    try:
        with edit_document(root / "settings.json") as document:
            current = document.get(HR.API_KEY_HELPER_SETTING)
            if current and HR.API_KEY_HELPER_MODULE not in str(current):
                return False
            wanted = helper_command(_best_python())
            if current != wanted:
                document[HR.API_KEY_HELPER_SETTING] = wanted
    except (OSError, ValueError, TimeoutError):
        return False
    return True
