"""mcp-remote credential command; stdout is a private header protocol, never a log."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

from .commands.shared import CONFIG_PATH
from .config_documents import read_document
from .deployment import resolve
from .mcp_auth_constants import (
    AGENT_TOKEN_PATTERN,
    AUTHORIZATION_HEADER,
    MCP_CREDENTIAL_ERROR,
    MCP_CREDENTIAL_FAILURE_EVENT,
    MCP_SERVER_URL_ENV,
    PRIVATE_FILE_PUBLIC_BITS,
)


def credential_headers(
    server_url: str, config_path: Path | None = None
) -> dict[str, str]:
    path = config_path or CONFIG_PATH
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError("Credential store must be a regular file")
    if os.name != "nt" and (
        metadata.st_uid != os.getuid() or metadata.st_mode & PRIVATE_FILE_PUBLIC_BITS
    ):
        raise ValueError("Credential store must be private to its owner")
    config = read_document(path)
    endpoint = resolve(config).mcp
    if not isinstance(server_url, str) or server_url.rstrip("/") != endpoint.rstrip(
        "/"
    ):
        raise ValueError("MCP destination does not match selected deployment")
    token = config.get("agent_token")
    if not isinstance(token, str) or re.fullmatch(AGENT_TOKEN_PATTERN, token) is None:
        raise ValueError("Agent credential is unavailable")
    return {AUTHORIZATION_HEADER: "Bearer " + token}


def main() -> int:
    try:
        # Prevent accidental terminal disclosure. The bridge supplies the bound URL
        # and captures this protocol output; it never logs credential-command stdout.
        if sys.stdout.isatty():
            raise ValueError("Credential protocol requires a pipe")
        destination = os.environ.get(MCP_SERVER_URL_ENV)
        if not destination:
            raise ValueError("Credential command must be invoked by the MCP bridge")
        headers = credential_headers(destination)
        json.dump(headers, sys.stdout)
        sys.stdout.write("\n")
        return 0
    except (OSError, ValueError, TypeError, AttributeError):
        print(
            json.dumps(
                {
                    "event": MCP_CREDENTIAL_FAILURE_EVENT,
                    "level": "error",
                    "message": MCP_CREDENTIAL_ERROR,
                }
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
