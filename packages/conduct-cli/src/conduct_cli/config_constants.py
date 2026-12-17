"""Shared bounds and messages for local configuration readers and writers."""

MAX_CONFIG_BYTES = 1_000_000

# `conduct guard tool setup` for a client whose configuration folder is absent.
TOOL_NOT_INSTALLED_MESSAGE = (
    "{tool}: not installed (config folder {folder} missing); nothing written. "
    "Install and start {tool} once, then repeat the command."
)
