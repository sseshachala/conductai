"""Build and recognise Conduct-owned MCP entries without embedding credentials."""

from __future__ import annotations

import ntpath
import os
import re
import shlex
import sys

from .mcp_auth_constants import MCP_HEADER_PYTHON_ARGS, MCP_REMOTE_PACKAGE


def header_command(python: str | None = None, windows: bool | None = None) -> str:
    executable = python or sys.executable
    windows = os.name == "nt" if windows is None else windows
    if windows:
        # cmd.exe expands percent/exclamation variables even inside double quotes.
        if any(character in executable for character in '\r\n"%!'):
            raise ValueError("Unsupported credential-helper interpreter path")
        return '"' + executable + '" ' + " ".join(MCP_HEADER_PYTHON_ARGS)
    return shlex.join([executable, *MCP_HEADER_PYTHON_ARGS])


def managed_entry(endpoint: str) -> dict:
    return {
        "command": "npx",
        "args": [
            "-y",
            MCP_REMOTE_PACKAGE,
            endpoint,
            "--header-command",
            header_command(),
            "--no-oauth",
            "--silent",
        ],
    }


def dynamic_entry(entry: object, endpoint: str | None = None) -> bool:
    if not isinstance(entry, dict) or entry.get("command") != "npx":
        return False
    args = entry.get("args")
    if (
        not isinstance(args, list)
        or len(args) != 7
        or args[:2] != ["-y", MCP_REMOTE_PACKAGE]
        or not isinstance(args[2], str)
        or args[3] != "--header-command"
        or not isinstance(args[4], str)
        or args[5:] != ["--no-oauth", "--silent"]
        or (endpoint is not None and args[2] != endpoint)
    ):
        return False
    for windows in (False, True):
        try:
            command = shlex.split(args[4], posix=not windows)
        except ValueError:
            continue
        if windows:
            command = [
                part[1:-1] if part.startswith('"') and part.endswith('"') else part
                for part in command
            ]
        if (
            len(command) == 4
            and tuple(command[1:]) == MCP_HEADER_PYTHON_ARGS
            and re.fullmatch(
                r"python(?:[0-9]+(?:\.[0-9]+)*)?(?:\.exe)?",
                ntpath.basename(command[0]),
                re.IGNORECASE,
            )
        ):
            return True
    return False


def entry_endpoint(entry: object) -> str | None:
    if not isinstance(entry, dict):
        return None
    if dynamic_entry(entry):
        return entry["args"][2]
    args = entry.get("args")
    if isinstance(args, list) and len(args) == 5 and isinstance(args[2], str):
        return args[2]
    endpoint = entry.get("url")
    return endpoint if isinstance(endpoint, str) else None
