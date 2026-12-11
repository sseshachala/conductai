"""Shared cross-module contracts (E01-S04, #2681)."""
from app.contracts.dedup import Admission, IdempotencyConflict, InMemoryEventDeduper
from app.contracts.events import (
    Actor,
    Correlation,
    Provenance,
    Redaction,
    SecretInPayloadError,
    SecurityEvent,
    UnsupportedSchemaVersion,
    build_event,
    parse_event,
)

__all__ = [
    "Actor", "Admission", "Correlation", "IdempotencyConflict", "InMemoryEventDeduper",
    "Provenance", "Redaction", "SecretInPayloadError", "SecurityEvent",
    "UnsupportedSchemaVersion", "build_event", "parse_event",
]
