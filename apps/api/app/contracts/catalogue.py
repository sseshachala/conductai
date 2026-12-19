"""Contract catalogue: JSON Schemas for every shared contract (E01-S04, #2681)."""
from __future__ import annotations

from typing import Any

from app.contracts.constants import CURRENT_SCHEMA_VERSION, ENTITY_SCHEMA_VERSION
from app.contracts.entities import ENTITY_MODELS
from app.contracts.events import SecurityEvent


def build_catalogue() -> dict[str, Any]:
    return {
        "catalogue_version": ENTITY_SCHEMA_VERSION,
        "event_schema_version": CURRENT_SCHEMA_VERSION,
        "events": {"SecurityEvent": SecurityEvent.model_json_schema()},
        "entities": {name: m.model_json_schema() for name, m in sorted(ENTITY_MODELS.items())},
    }
