"""Allowlist projection of the shared inventory, and drift against the last synced snapshot."""

from __future__ import annotations

import hashlib
import json

from .constants import (
    ALLOWED_DETECTIONS,
    ALLOWED_ERRORS,
    ALLOWED_EVIDENCE_FLAGS,
    ALLOWED_SCOPES,
    ALLOWED_SIGNALS,
    ALLOWED_TRANSPORTS,
    CREDENTIAL_PREFIX,
    HASH_PATTERN,
    LABEL_PATTERN,
    MAX_MCP_SERVERS,
    REDACTED,
)


def _label(value) -> str:
    if not isinstance(value, str) or not LABEL_PATTERN.fullmatch(value) or CREDENTIAL_PREFIX.match(value):
        return REDACTED
    return value


def _mcp_servers(values) -> list[dict]:
    servers = {}
    for item in values[:MAX_MCP_SERVERS] if isinstance(values, list) else []:
        if not isinstance(item, dict):
            continue
        identity = item.get("id")
        if not isinstance(identity, str) or not HASH_PATTERN.fullmatch(identity):
            continue
        if item.get("scope") not in ALLOWED_SCOPES or item.get("transport") not in ALLOWED_TRANSPORTS:
            continue
        servers[identity] = {
            "id": identity,
            "name": _label(item.get("name")),
            "scope": item["scope"],
            "transport": item["transport"],
            "disabled": item.get("disabled") is True,
        }
    return [servers[key] for key in sorted(servers)]


def _evidence(value) -> dict:
    value = value if isinstance(value, dict) else {}
    signals = value.get("signals")
    evidence = {
        "signals": sorted({s for s in signals if s in ALLOWED_SIGNALS}) if isinstance(signals, list) else [],
        **{key: value[key] for key in ALLOWED_EVIDENCE_FLAGS if isinstance(value.get(key), bool)},
    }
    if "mcp_servers" in value:
        evidence["mcp_servers"] = _mcp_servers(value["mcp_servers"])
    return evidence


def sanitize(report: dict, trigger: str) -> dict:
    """Build the upload from inventory.collect(); unknown keys never pass through."""
    agents = []
    seen = set()
    for item in report.get("agents", []):
        identity = item.get("installation_id")
        if not isinstance(identity, str) or not HASH_PATTERN.fullmatch(identity) or identity in seen:
            continue
        if item.get("detection") not in ALLOWED_DETECTIONS or not isinstance(item.get("framework"), str):
            continue
        seen.add(identity)
        agents.append({
            "installation_id": identity,
            "framework": item["framework"],
            "detection": item["detection"],
            "evidence": _evidence(item.get("evidence")),
        })
    agents.sort(key=lambda agent: agent["installation_id"])
    status = report.get("status") if report.get("status") in ("complete", "partial", "failed") else "partial"
    return {
        "schema_version": 2,
        "device_id": report["device_id"],
        "triggered_by": trigger,
        "status": status,
        "errors": sorted({e for e in report.get("errors", []) if e in ALLOWED_ERRORS}),
        "config_only": report.get("config_only") is True,
        "agents": agents,
    }


def snapshot(payload: dict) -> dict[str, str]:
    """Digest per installation of exactly the synced fields."""
    return {
        agent["installation_id"]: hashlib.sha256(
            json.dumps(agent, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        for agent in payload["agents"]
    }


def drift(previous: dict[str, str] | None, current: dict[str, str]) -> dict[str, int] | None:
    """None before the first successful sync: there is nothing to compare against."""
    if previous is None:
        return None
    return {
        "added": len(current.keys() - previous.keys()),
        "removed": len(previous.keys() - current.keys()),
        "changed": sum(previous[key] != value for key, value in current.items() if key in previous),
    }
