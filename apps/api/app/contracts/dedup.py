"""Replay/dedup semantics for the event envelope.

``EventDeduper`` is the interface; ``InMemoryEventDeduper`` is the reference
implementation used by tests and single-process consumers. A durable store
(unique index on ``(workspace_id, event_id)``) is a follow-up.
"""
from __future__ import annotations

import enum
from typing import Protocol

from app.contracts.events import SecurityEvent


class Admission(str, enum.Enum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"  # same key, same content: safe replay, no-op


class IdempotencyConflict(ValueError):
    """Same (workspace_id, event_id) replayed with different content."""


class EventDeduper(Protocol):
    def admit(self, event: SecurityEvent) -> Admission: ...


class InMemoryEventDeduper:
    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], str] = {}

    def admit(self, event: SecurityEvent) -> Admission:
        key, fp = event.idempotency_key, event.fingerprint()
        prior = self._seen.get(key)
        if prior is None:
            self._seen[key] = fp
            return Admission.ACCEPTED
        if prior == fp:
            return Admission.DUPLICATE
        raise IdempotencyConflict("event_id reused with different content")
