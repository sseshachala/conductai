"""Human-readable locations and protection guidance for the text report.

Display paths come from the static tool catalog (e.g. ``~/.claude.json``) or
name the override variable (``$CODEX_HOME/config.toml``); they never contain
the user's real home directory, project path or configured values. JSON
``source`` labels are unchanged so inventory IDs stay stable across versions.
"""

from __future__ import annotations

from typing import Optional

from ..tool_adapters import ADAPTERS
from .constants import (
    LEGACY_SCOPE_LABEL,
    PROJECT_DISPLAY_PREFIX,
    SOURCE_SIBLING_LABEL,
    TOOL_SETUP_COMMAND,
    TOOL_VERIFY_COMMAND,
    HomeLocation,
)
from .models import ScanReport, Subject


def scope_label(scope: str) -> str:
    return LEGACY_SCOPE_LABEL if scope == "legacy-user" else scope


def source_display(subject: Optional[Subject], scope: str, source: str) -> str:
    """Catalog-derived path for a configuration source; falls back to the label."""
    adapter = ADAPTERS.get(subject.framework) if subject else None
    if adapter is None:
        return source
    if scope == "project":
        return f"{PROJECT_DISPLAY_PREFIX}/{source}"
    if subject.home_location == HomeLocation.ENVIRONMENT and subject.home_variable:
        base = f"${subject.home_variable}"
    else:
        base = "~/" + "/".join(adapter.home_parts)
    if source == SOURCE_SIBLING_LABEL:
        return base + ".json"
    return f"{base}/{source}"


def location(
    subject: Optional[Subject], scope: str, source: str, fallback: str = "unknown"
) -> str:
    framework = subject.framework if subject else fallback
    return f"{framework} / {scope_label(scope)} / {source_display(subject, scope, source)}"


def conduct_entry_frameworks(report: ScanReport) -> set[str]:
    """Clients with an enabled, effective Conduct-managed MCP entry (shape match only)."""
    by_id = {subject.id: subject.framework for subject in report.subjects}
    return {
        by_id[server.subject_id]
        for server in report.mcp_servers
        if server.conduct_managed
        and not server.disabled
        and not server.overridden_by_scope
        and server.subject_id in by_id
    }


def tool_steps(report: ScanReport) -> tuple[list[str], list[str]]:
    """(clients needing setup, clients to verify), in report order."""
    managed = conduct_entry_frameworks(report)
    frameworks = [subject.framework for subject in report.subjects]
    return [f for f in frameworks if f not in managed], frameworks


def tool_step_lines(report: ScanReport) -> list[str]:
    setup, verify = tool_steps(report)
    managed = [f for f in verify if f not in setup]
    lines = []
    if setup:
        lines += [
            "  " + TOOL_SETUP_COMMAND.format(tool="<tool>"),
            "    Only after review: change this tool's hooks, MCP and supported routing configuration.",
            "    Not yet set up: " + ", ".join(setup),
        ]
    if verify:
        lines += [
            "  " + TOOL_VERIFY_COMMAND.format(tool="<tool>"),
            "    After restarting the tool: inspect configuration and gateway connectivity; enforcement remains unverified.",
            "    Tools: " + ", ".join(verify),
        ]
    if managed:
        lines.append("    Conduct MCP entry already configured: " + ", ".join(managed))
    return lines
