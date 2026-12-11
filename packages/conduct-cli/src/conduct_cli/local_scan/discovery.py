"""Read-only installation and home evidence, kept separate from configuration claims."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from conduct_cli.tool_adapters import ToolAdapter
from conduct_cli.tool_catalog import TOOLS

from .constants import (
    DOCUMENTED_PRECEDENCE,
    MACOS_PLATFORM,
    MACOS_SYSTEM_APPLICATIONS,
    MACOS_USER_APPLICATIONS,
    SURFACE_PROBES,
    HomeLocation,
    InstallationStatus,
)
from .models import Subject, SurfaceEvidence


def application_dirs() -> tuple[Path, ...]:
    """macOS application folders; other platforms have no bundle probe."""
    if sys.platform != MACOS_PLATFORM:
        return ()
    return (Path(MACOS_SYSTEM_APPLICATIONS), Path.home() / MACOS_USER_APPLICATIONS)


def _installation(surface: str) -> InstallationStatus:
    """Existence checks only: nothing is executed, opened or reported by path."""
    executables, bundles = SURFACE_PROBES.get(surface, ((), ()))
    folders = application_dirs() if bundles else ()
    if not executables and not folders:
        return InstallationStatus.NOT_ASSESSED
    try:
        if any(shutil.which(name) for name in executables):
            return InstallationStatus.FOUND
        if any((folder / bundle).is_dir() for folder in folders for bundle in bundles):
            return InstallationStatus.FOUND
    except (OSError, ValueError):
        return InstallationStatus.NOT_ASSESSED
    return InstallationStatus.NOT_FOUND


def describe(subject: Subject, tool: str, adapter: ToolAdapter) -> None:
    """Attach catalog surfaces, home origin and documented precedence to a subject."""
    surfaces = TOOLS.get(tool, {}).get("surfaces", ())
    subject.surfaces = [SurfaceEvidence(surface, _installation(surface)) for surface in surfaces]
    override = os.environ.get(adapter.home_env, "") if adapter.home_env else ""
    if override.strip():
        subject.home_location = HomeLocation.ENVIRONMENT
        subject.home_variable = adapter.home_env
    subject.documented_precedence = list(DOCUMENTED_PRECEDENCE.get(tool, ()))


def count_cross_scope_duplicates(names_by_source: list[set[str]]) -> int:
    """Count server names defined by more than one inspected source; names never leave."""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for names in names_by_source:
        duplicates |= seen & names
        seen |= names
    return len(duplicates)
