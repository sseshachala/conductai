"""Versioned security-event envelope (E01-S04, #2681).

One envelope for every module that emits security/governance events. The
envelope refuses secret-like payload values; use ``build_event`` to redact
first. Compatibility rules: docs/architecture/shared-contracts.md.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.contracts.constants import (
    CURRENT_SCHEMA_VERSION,
    EVENT_TYPE_MAX_LEN,
    EVENT_TYPE_RE,
    MAX_ID_LEN,
    REDACTION_RULESET_VERSION,
    REDACTION_STATE_NOT_REQUIRED,
    REDACTION_STATE_REDACTED,
    SCHEMA_VERSION_RE,
    SUPPORTED_MAJOR_VERSIONS,
)
from app.contracts.redaction import find_secrets, redact_payload


class UnsupportedSchemaVersion(ValueError):
    """Major version unknown to this reader, or malformed version string."""


class SecretInPayloadError(ValueError):
    """Payload contains secret-like values; values are never echoed."""


def _split_version(value: str) -> tuple[int, int]:
    m = SCHEMA_VERSION_RE.match(value or "")
    if not m:
        raise UnsupportedSchemaVersion("schema_version must look like 'MAJOR.MINOR'")
    return int(m.group(1)), int(m.group(2))


def _short_id(value: str, field: str) -> str:
    if not value or len(value) > MAX_ID_LEN:
        raise ValueError(f"{field} must be 1..{MAX_ID_LEN} chars")
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Actor(_Strict):
    type: Literal["user", "agent", "service", "system"]
    id: str  # opaque id (Clerk user id, agent_identities.id, service name); no email

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _short_id(v, "actor.id")


class Correlation(_Strict):
    request_id: str
    correlation_id: str | None = None
    causation_id: UUID | None = None  # event_id of the event that caused this one

    @field_validator("request_id", "correlation_id")
    @classmethod
    def _ids(cls, v: str | None) -> str | None:
        return None if v is None else _short_id(v, "correlation id")


class Provenance(_Strict):
    source: Literal["hook", "gateway", "mcp", "workflow", "cli", "api", "web", "worker", "webhook"]
    emitter: str  # module/service name, e.g. "guard.gateway"
    emitter_version: str | None = None

    @field_validator("emitter")
    @classmethod
    def _emitter(cls, v: str) -> str:
        return _short_id(v, "provenance.emitter")


class Redaction(_Strict):
    state: Literal["redacted", "not_required"]
    ruleset: str = REDACTION_RULESET_VERSION
    redacted_fields: list[str] = Field(default_factory=list)  # paths/labels only


class SecurityEvent(_Strict):
    schema_version: str = CURRENT_SCHEMA_VERSION
    event_id: UUID  # idempotency key, unique per (workspace_id, event_id)
    event_type: str
    occurred_at: datetime
    recorded_at: datetime
    workspace_id: UUID  # tenant; required
    installation_id: str | None = None  # agent installation / device; None for server-side
    actor: Actor
    correlation: Correlation
    provenance: Provenance
    redaction: Redaction
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def _version(cls, v: str) -> str:
        major, _ = _split_version(v)
        if major not in SUPPORTED_MAJOR_VERSIONS:
            raise UnsupportedSchemaVersion(f"unsupported schema major version {major}")
        return v

    @field_validator("event_type")
    @classmethod
    def _type(cls, v: str) -> str:
        if len(v) > EVENT_TYPE_MAX_LEN or not EVENT_TYPE_RE.match(v):
            raise ValueError("event_type must be dotted lower_snake, e.g. guard.decision.recorded")
        return v

    @field_validator("installation_id")
    @classmethod
    def _inst(cls, v: str | None) -> str | None:
        return None if v is None else _short_id(v, "installation_id")

    @field_validator("occurred_at", "recorded_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("timestamps must be timezone-aware")
        return v.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _no_secrets(self) -> "SecurityEvent":
        findings = find_secrets(self.payload)
        if findings:
            # paths/labels only; never the values
            raise SecretInPayloadError(f"payload contains secret-like values at: {findings}")
        return self

    def fingerprint(self) -> str:
        """Stable hash of the content (excludes recorded_at, which is per-delivery)."""
        body = self.model_dump(mode="json", exclude={"recorded_at"})
        blob = json.dumps(body, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    @property
    def idempotency_key(self) -> tuple[str, str]:
        return (str(self.workspace_id), str(self.event_id))


def build_event(
    *,
    event_id: UUID,
    event_type: str,
    workspace_id: UUID,
    actor: Actor,
    correlation: Correlation,
    provenance: Provenance,
    payload: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
    installation_id: str | None = None,
) -> SecurityEvent:
    """Redact the payload, then build a validated event."""
    clean, found = redact_payload(payload or {})
    now = datetime.now(timezone.utc)
    return SecurityEvent(
        event_id=event_id,
        event_type=event_type,
        occurred_at=occurred_at or now,
        recorded_at=now,
        workspace_id=workspace_id,
        installation_id=installation_id,
        actor=actor,
        correlation=correlation,
        provenance=provenance,
        redaction=Redaction(
            state=REDACTION_STATE_REDACTED if found else REDACTION_STATE_NOT_REQUIRED,
            redacted_fields=found,
        ),
        payload=clean,
    )


def parse_event(data: dict[str, Any]) -> SecurityEvent:
    """Parse an inbound event with forward compatibility.

    Same major, newer minor: unknown top-level fields are dropped (additive
    changes only within a major). Unknown major: UnsupportedSchemaVersion.
    """
    major, minor = _split_version(str(data.get("schema_version", "")))
    if major not in SUPPORTED_MAJOR_VERSIONS:
        raise UnsupportedSchemaVersion(f"unsupported schema major version {major}")
    _, cur_minor = _split_version(CURRENT_SCHEMA_VERSION)
    if minor > cur_minor:
        data = {k: v for k, v in data.items() if k in SecurityEvent.model_fields}
    return SecurityEvent.model_validate(data)
