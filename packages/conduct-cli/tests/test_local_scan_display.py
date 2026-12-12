"""Text-report locations and protection guidance (0.18.1 output polish)."""

from types import SimpleNamespace

from conduct_cli.local_scan import cli
from conduct_cli.local_scan.constants import SOURCE_SIBLING_LABEL, HomeLocation
from conduct_cli.local_scan.display import (
    conduct_entry_frameworks,
    location,
    source_display,
    tool_step_lines,
)
from conduct_cli.local_scan.models import Subject


def _subject(framework, sid=None, **kw):
    return Subject(id=sid or f"s-{framework}", framework=framework, **kw)


def _server(subject, managed=True, disabled=False, overridden=None):
    return SimpleNamespace(
        subject_id=subject.id,
        conduct_managed=managed,
        disabled=disabled,
        overridden_by_scope=overridden,
    )


def _report(subjects, servers):
    return SimpleNamespace(subjects=subjects, mcp_servers=servers)


def test_catalog_paths_replace_internal_labels():
    claude = _subject("claude-code")
    assert source_display(claude, "user", SOURCE_SIBLING_LABEL) == "~/.claude.json"
    assert source_display(claude, "legacy-user", "settings.json") == "~/.claude/settings.json"
    assert location(claude, "legacy-user", "settings.json").startswith(
        "claude-code / user (legacy location) / "
    )
    assert source_display(_subject("codex"), "user", "config.toml") == "~/.codex/config.toml"
    assert source_display(claude, "project", ".mcp.json") == "<project>/.mcp.json"


def test_custom_home_names_the_variable_not_the_path():
    codex = _subject(
        "codex", home_location=HomeLocation.ENVIRONMENT, home_variable="CODEX_HOME"
    )
    assert source_display(codex, "user", "config.toml") == "$CODEX_HOME/config.toml"


def test_unknown_subject_falls_back_without_guessing():
    assert source_display(None, "user", "x.json") == "x.json"
    assert location(None, "local", "local configuration", "scan").startswith("scan / ")


def test_conduct_entry_only_counts_when_enabled_and_effective():
    a, b, c, d = (_subject(f) for f in ("claude-code", "codex", "cursor", "copilot-cli"))
    report = _report(
        [a, b, c, d],
        [
            _server(a),
            _server(b, disabled=True),
            _server(c, overridden="project"),
            _server(d, managed=False),
        ],
    )
    assert conduct_entry_frameworks(report) == {"claude-code"}


def test_configured_clients_get_verify_only_guidance():
    a, b = _subject("claude-code"), _subject("cursor")
    report = _report([a, b], [_server(a)])
    steps = [s["command"] for s in cli.protection_steps(report)]
    assert "conduct guard tool setup --tool claude-code" not in steps
    assert "conduct guard tool verify --tool claude-code" in steps
    assert "conduct guard tool setup --tool cursor" in steps
    text = "\n".join(tool_step_lines(report))
    assert "Not yet set up: cursor" in text
    assert "Conduct MCP entry already configured: claude-code" in text
    assert "Tools: claude-code, cursor" in text
    assert text.count("conduct guard tool") == 2


def test_all_configured_omits_setup_line():
    a = _subject("codex")
    text = "\n".join(tool_step_lines(_report([a], [_server(a)])))
    assert "tool setup" not in text and "tool verify --tool <tool>" in text
