"""Passive checks: inspect configuration values without returning or executing them."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, urlsplit

from .constants import (
    BYPASS_PERMISSION_MODE,
    HTTP_SCHEME,
    LOCAL_HOSTS,
    NO_APPROVAL_POLICY,
    PLACEHOLDER_PATTERN,
    REMOTE_SCHEMES,
    SECRET_FIELD_NAMES,
    SECRET_FIELD_PARTS,
    SECRET_REFERENCE_FIELDS,
    UNRESTRICTED_SANDBOX,
    Rule,
)


def secret_field(key: str) -> bool:
    normalised = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(normalised.endswith(name) for name in SECRET_FIELD_NAMES) or any(
        part in normalised for part in SECRET_FIELD_PARTS
    )


def literal_value(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    candidate = re.sub(r"(?i)^Bearer\s+", "", value.strip())
    return re.fullmatch(PLACEHOLDER_PATTERN, candidate) is None


def _credential_arguments(args: list) -> bool:
    for index, value in enumerate(args):
        if not isinstance(value, str):
            raise TypeError("Invalid argument")
        if value.startswith("--"):
            key, separator, inline = value.partition("=")
            if secret_field(key):
                following = args[index + 1] if index + 1 < len(args) else None
                if literal_value(inline if separator else following):
                    return True
        key, separator, content = value.partition(":")
        if separator and secret_field(key) and literal_value(content):
            return True
    return False


def server_rules(entry: dict) -> set[Rule]:
    rules: set[Rule] = set()
    # Configured environment-variable names and values are never copied into evidence.
    for field in ("env", "headers", "http_headers", "httpHeaders"):
        values = entry.get(field, {})
        if not isinstance(values, dict):
            raise TypeError("Invalid credential mapping")
        if any(secret_field(key) and literal_value(value) for key, value in values.items()):
            rules.add(Rule.INLINE_CREDENTIAL)
    if any(
        key not in SECRET_REFERENCE_FIELDS and secret_field(key) and literal_value(value)
        for key, value in entry.items()
    ):
        rules.add(Rule.INLINE_CREDENTIAL)
    args = entry.get("args", [])
    if not isinstance(args, list):
        raise TypeError("Invalid arguments")
    if _credential_arguments(args):
        rules.add(Rule.INLINE_CREDENTIAL)

    endpoints = [entry[key] for key in ("url", "serverUrl") if key in entry]
    endpoints.extend(
        value
        for value in args
        if isinstance(value, str) and value.startswith(("http://", "https://"))
    )
    if not endpoints and not isinstance(entry.get("command"), str):
        raise ValueError("Missing MCP command or URL")
    for endpoint in endpoints:
        if not isinstance(endpoint, str):
            raise TypeError("Invalid endpoint")
        url = urlsplit(endpoint)
        if url.scheme not in REMOTE_SCHEMES or not url.hostname:
            raise ValueError("Unsupported endpoint")
        if (
            url.username
            or url.password
            or any(
                secret_field(key) and literal_value(value)
                for key, value in parse_qsl(url.query)
            )
        ):
            rules.add(Rule.INLINE_CREDENTIAL)
        if url.scheme == HTTP_SCHEME:
            try:
                loopback = ipaddress.ip_address(url.hostname).is_loopback
            except ValueError:
                loopback = url.hostname.lower() in LOCAL_HOSTS
            if not loopback:
                rules.add(Rule.INSECURE_TRANSPORT)
    return rules


def agent_rules(tool: str, document: dict) -> set[Rule]:
    if tool == "codex" and (
        document.get("sandbox_mode") == UNRESTRICTED_SANDBOX
        and document.get("approval_policy") == NO_APPROVAL_POLICY
    ):
        return {Rule.UNRESTRICTED_CODEX}
    permissions = document.get("permissions", {})
    if (
        tool == "claude-code"
        and isinstance(permissions, dict)
        and permissions.get("defaultMode") == BYPASS_PERMISSION_MODE
    ):
        return {Rule.BYPASSED_APPROVAL}
    return set()
