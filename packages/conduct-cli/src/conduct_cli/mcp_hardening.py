"""Explicit local migration of Conduct-owned inline MCP credentials."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

from .config_documents import read_document
from .deployment import is_hosted_mcp_move, resolve
from .mcp_auth_constants import (
    AGENT_TOKEN_PATTERN,
    HARDENING_FAILED_EVENT,
    HARDENING_SIGN_IN_REQUIRED,
    PRIVATE_FILE_MODE,
    TRANSPORT_FIELDS,
)
from .mcp_client_config import dynamic_entry, entry_endpoint, managed_entry
from .tool_adapters import ADAPTERS, CONDUCT_MCP_KEY, LEGACY_MCP_KEYS
from .tool_config import edit_document


def _migrate_entry(entry: object, endpoint: str) -> dict | None:
    from .guard_commands.tool_lifecycle import owned_mcp

    if not isinstance(entry, dict) or dynamic_entry(entry):
        return None
    current_endpoint = entry_endpoint(entry)
    if not current_endpoint or not owned_mcp(entry, current_endpoint):
        return None
    if current_endpoint != endpoint and not is_hosted_mcp_move(
        current_endpoint, endpoint
    ):
        return None
    # Preserve user metadata; extra native headers may carry required routing context.
    for field in ("headers", "http_headers", "httpHeaders"):
        headers = entry.get(field, {})
        if not isinstance(headers, dict) or any(
            key.lower() != "authorization" for key in headers
        ):
            return None
    migrated = {
        key: value for key, value in entry.items() if key not in TRANSPORT_FIELDS
    }
    migrated.update(managed_entry(endpoint))
    return migrated


class SignInRequired(ValueError):
    """No usable Conduct agent credential; the user must run `conduct login`."""


def harden(apply: bool = False) -> dict:
    from .commands.shared import CONFIG_PATH

    config = read_document(CONFIG_PATH)
    if (
        not isinstance(config.get("agent_token"), str)
        or not config["agent_token"]
        or not re.fullmatch(AGENT_TOKEN_PATTERN, config["agent_token"])
    ):
        raise SignInRequired("Conduct sign-in required")
    endpoint = resolve(config).mcp
    if CONFIG_PATH.is_symlink():
        raise ValueError("Credential store must be a regular file")
    if apply and os.name != "nt":
        if CONFIG_PATH.stat().st_uid != os.getuid():
            raise ValueError("Credential store owner mismatch")
        CONFIG_PATH.chmod(PRIVATE_FILE_MODE)
    result = {
        "mode": "apply" if apply else "preview",
        "entries": [],
        "issues": [],
        "restart_required": False,
    }
    for tool, adapter in ADAPTERS.items():
        for source in adapter.mcp_sources():
            if not source.path.exists():
                continue
            try:
                if source.path.is_symlink():
                    raise ValueError("Symlinked configuration is not writable")
                document = read_document(source.path)
                servers = document.get(source.key, {})
                if not isinstance(servers, dict):
                    raise TypeError("Invalid MCP map")
                candidates = {
                    key: _migrate_entry(servers.get(key), endpoint)
                    for key in (CONDUCT_MCP_KEY, *LEGACY_MCP_KEYS)
                }
                candidates = {
                    key: value for key, value in candidates.items() if value is not None
                }
                if not candidates:
                    continue
                if apply:
                    with edit_document(source.path) as current:
                        current_servers = current.get(source.key, {})
                        for key, replacement in candidates.items():
                            # Revalidate under the configuration lock; no stale overwrite.
                            refreshed = _migrate_entry(
                                current_servers.get(key), endpoint
                            )
                            if refreshed != replacement:
                                raise ValueError(
                                    "MCP configuration changed; preview again"
                                )
                            current_servers[key] = replacement
                    result["restart_required"] = True
                result["entries"].append(
                    {
                        "tool": tool,
                        "scope": source.scope,
                        "credential_copies_removed": len(candidates),
                    }
                )
            except (OSError, ValueError, TypeError, TimeoutError):
                result["issues"].append(
                    {
                        "tool": tool,
                        "scope": source.scope,
                        "code": "configuration_not_migrated",
                    }
                )
    return result


class HardenParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, "Invalid hardening arguments. Run conduct mcp harden --help.\n")


def main(argv: list[str] | None = None) -> int:
    parser = HardenParser(
        prog="conduct mcp harden",
        description="Preview removal of Conduct-owned inline MCP credentials; no network calls.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the previewed migration; restart affected clients afterwards",
    )
    args = parser.parse_args(argv)
    try:
        result = harden(args.apply)
    except SignInRequired:
        # Same convention as other sign-in-required commands: message, exit 1.
        print(HARDENING_SIGN_IN_REQUIRED, file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, TimeoutError):
        print(
            json.dumps(
                {
                    "event": HARDENING_FAILED_EVENT,
                    "level": "error",
                    "code": "migration_unavailable",
                }
            ),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, indent=2))
    return 2 if result["issues"] else 0
