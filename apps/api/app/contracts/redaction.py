"""Redaction and secret-refusal helpers for event payloads.

Builds on ``app.core.pii.redact_secrets`` (the canonical detector) and adds a
key-name check so structured payloads cannot smuggle secrets under obvious keys.
Findings report labels and key paths only, never the matched values.
"""
from __future__ import annotations

from typing import Any

from app.contracts.constants import (
    MAX_PAYLOAD_DEPTH,
    REDACTED_PLACEHOLDER,
    SENSITIVE_KEY_RE,
)
from app.core.pii import redact_secrets


class PayloadTooDeepError(ValueError):
    pass


def _walk(node: Any, path: str, depth: int, found: list[str]) -> Any:
    if depth > MAX_PAYLOAD_DEPTH:
        raise PayloadTooDeepError(f"payload nesting exceeds {MAX_PAYLOAD_DEPTH}")
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, val in node.items():
            child = f"{path}.{key}" if path else str(key)
            if (
                isinstance(val, str)
                and val
                and val != REDACTED_PLACEHOLDER
                and SENSITIVE_KEY_RE.search(str(key))
            ):
                found.append(f"{child}:key")
                out[key] = REDACTED_PLACEHOLDER
            else:
                out[key] = _walk(val, child, depth + 1, found)
        return out
    if isinstance(node, (list, tuple)):
        return [_walk(v, f"{path}[{i}]", depth + 1, found) for i, v in enumerate(node)]
    if isinstance(node, str):
        clean, labels = redact_secrets(node)
        found.extend(f"{path}:{label}" for label in labels)
        return clean
    return node


def redact_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return (redacted copy, findings). Findings are ``path:label`` strings."""
    found: list[str] = []
    return _walk(payload, "", 0, found), found


def find_secrets(payload: dict[str, Any]) -> list[str]:
    """Return ``path:label`` findings without modifying the payload."""
    return redact_payload(payload)[1]
