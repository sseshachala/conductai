"""Event-origin contract: which machine and client produced a Guard event.

Field and header names are a contract with the API (guard event ingest and
the gateway). Do not rename them without changing the server side.
"""
from __future__ import annotations

DIST_NAME = "conduct-cli"

# Server columns are String(255) / String(128).
HOSTNAME_MAX = 255
OS_INFO_MAX = 128
CLIENT_VERSION_MAX = 64

# Hook event payload fields (POST /guard/events and /guard/events/usage).
FIELD_HOSTNAME = "hostname"
FIELD_OS_INFO = "os_info"
FIELD_DEVICE_ID = "device_id"
FIELD_CLIENT_VERSION = "client_version"

# Gateway request headers, lower-case as sent.
HEADER_DEVICE_ID = "x-conductai-device-id"
HEADER_HOSTNAME = "x-conductai-hostname"
HEADER_OS = "x-conductai-os"
ORIGIN_HEADERS = (HEADER_DEVICE_ID, HEADER_HOSTNAME, HEADER_OS)

# Claude Code reads extra request headers from this variable, one
# "Name: value" per line.
CLAUDE_HEADERS_ENV = "ANTHROPIC_CUSTOM_HEADERS"

# Marks the managed block in ~/.conduct/env and env.ps1 so it can be swapped
# for a strip-only block when Claude Code is removed.
BLOCK_BEGIN = "# >>> conduct origin headers (Claude Code) >>>"
BLOCK_END = "# <<< conduct origin headers (Claude Code) <<<"

# Windows 11 still reports release "10"; builds from 22000 are Windows 11.
WINDOWS_11_BUILD = 22000
