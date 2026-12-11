"""Bounded configuration parsing without execution, logging or persistence."""

from __future__ import annotations

import json
from pathlib import Path

from conduct_cli.config_constants import MAX_CONFIG_BYTES


def read_document(path: Path) -> dict:
    if not path.exists():
        return {}
    if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError("Oversized configuration")
    with path.open("rb") as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("Oversized configuration")
    text = raw.decode("utf-8")
    if path.suffix == ".toml":
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib
        result = tomllib.loads(text)
    else:
        result = json.loads(text)
    if not isinstance(result, dict):
        raise TypeError("Expected an object")
    return result
