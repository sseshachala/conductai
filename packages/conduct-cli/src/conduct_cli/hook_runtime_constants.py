"""Hook runtime version-skew detection (#2687).

AI clients run Conduct hooks with the interpreter written into their hook
command. If ``pip install --upgrade conduct-cli`` upgrades another
interpreter, the hook keeps importing the old conduct-cli. These constants
drive the check in ``guard_commands/hook_runtime.py`` and the warning in the
``~/.conduct/hook.py`` launcher.
"""
from __future__ import annotations

DIST_NAME = "conduct-cli"

# Read the installed conduct-cli version of another interpreter. Passed as one
# ``-c`` argument in an argv list (never through a shell). One line, so batch
# shims on Windows pass it intact. Exits non-zero when conduct-cli is missing.
PROBE_SCRIPT = f"import importlib.metadata as m; print(m.version({DIST_NAME!r}))"
PROBE_TIMEOUT_SEC = 5
# Longest version string accepted from a probe; anything else is ignored.
PROBE_MAX_CHARS = 64

FIX_COMMAND = "conduct guard sync"

# Labels shown to people.
TOOL_LABELS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "copilot-cli": "Copilot CLI",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
}
NOT_INSTALLED = "not installed"

# Placeholder in the hook.py template, replaced with the writer's version.
WRITER_VERSION_PLACEHOLDER = "__CONDUCT_WRITER_VERSION__"

# #2686: what the pre-tool launcher does when the hook cannot run (conduct-cli
# missing for that interpreter, or an unexpected error). Read from the local
# Guard config without importing conduct-cli.
CONFIG_RELATIVE_PATH = ".conduct/config.json"
LAUNCHER_FAIL_CLOSED_MESSAGE = (
    "[ConductGuard] %s - tool call blocked (fail-closed). Run: " + FIX_COMMAND + "\n"
)
LAUNCHER_FAIL_OPEN_MESSAGE = "[ConductGuard] %s - tool call allowed (fail-open). Run: " + FIX_COMMAND + "\n"

# Claude Code apiKeyHelper: Claude Code re-runs it every 5 minutes and after a
# 401/403, so a long session picks up a refreshed Conduct token (#2686 follow-up).
API_KEY_HELPER_MODULE = "conduct_cli.hooks.api_key_helper"
API_KEY_HELPER_SETTING = "apiKeyHelper"
API_KEY_REFRESH_WINDOW_SECONDS = 300
API_KEY_HELPER_NO_TOKEN_MESSAGE = "[Conduct] No Conduct session on this machine. Run: conduct login\n"
