"""Install and remove booster hooks, MCP entries and instruction blocks."""
from __future__ import annotations

import json
from pathlib import Path

import click

from booster.hook_scripts import (
    _AGENT_INJECT_SCRIPT,
    _GATE_SCRIPT,
    _GREP_NUDGE_SCRIPT,
    _ROUTE_SCRIPT,
    _SESSION_START_SCRIPT,
    _STOP_SCRIPT,
    _agent_inject_command,
    _grep_hook_command,
    _hook_command,
    _route_hook_command,
    _session_start_command,
    _stop_command,
    HOOK_SCRIPT_NAMES,
    is_booster_hook_command,
    hook_command,
)


def _is_legacy_booster_command(command: str) -> bool:
    """A booster hook command from an older release (git rev-parse form)."""
    return is_booster_hook_command(command) and command not in {hook_command(n) for n in HOOK_SCRIPT_NAMES}


_MCP_ENTRY = {"command": "booster", "args": ["serve"]}

_CLAUDE_MD_BLOCK = """\
<!-- booster:start -->
## Agent Booster — Context-Efficient Reads

Prefer booster MCP tools over native Read/Grep:
- `mcp__agent-booster__search_context` instead of Grep — semantic search across all indexed symbols
- `mcp__agent-booster__smart_read` instead of Read — returns only relevant symbol slices for a task
- `mcp__agent-booster__get_symbols` to survey a file's structure before reading
- `mcp__agent-booster__route_model` at the start of any non-trivial task to pick the right model tier

Run `booster gain` to see token savings.
<!-- booster:end -->"""


def _merge_mcp_json(root: Path) -> None:
    mcp_path = root / ".mcp.json"
    data: dict = {}
    if mcp_path.exists():
        data = json.loads(mcp_path.read_text())
    data.setdefault("mcpServers", {})["agent-booster"] = _MCP_ENTRY
    mcp_path.write_text(json.dumps(data, indent=2) + "\n")
    click.echo(f"  wrote {mcp_path.relative_to(root)}")


def _remove_mcp_json(root: Path) -> None:
    mcp_path = root / ".mcp.json"
    if not mcp_path.exists():
        return
    data = json.loads(mcp_path.read_text())
    data.get("mcpServers", {}).pop("agent-booster", None)
    if not data.get("mcpServers"):
        data.pop("mcpServers", None)
    if data:
        mcp_path.write_text(json.dumps(data, indent=2) + "\n")
    else:
        mcp_path.unlink()
    click.echo(f"  cleaned {mcp_path.relative_to(root)}")


def _append_claude_md(root: Path) -> None:
    _append_rules_block(root / "CLAUDE.md", _CLAUDE_MD_BLOCK, "CLAUDE.md")


def _remove_claude_md(root: Path) -> None:
    _remove_rules_block(root / "CLAUDE.md", "CLAUDE.md")


def _append_rules_block(path: Path, block: str, label: str) -> None:
    existing = path.read_text() if path.exists() else ""
    if "<!-- booster:start -->" in existing:
        click.echo(f"  {label} already has booster block — skipped")
        return
    sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
    path.write_text(existing + sep + block + "\n")
    click.echo(f"  appended booster block to {label}")


def _remove_rules_block(path: Path, label: str) -> None:
    if not path.exists():
        return
    text = path.read_text()
    start = text.find("<!-- booster:start -->")
    end = text.find("<!-- booster:end -->")
    if start == -1 or end == -1:
        return
    end += len("<!-- booster:end -->")
    cleaned = (text[:start].rstrip() + "\n" + text[end:].lstrip()).strip()
    if cleaned:
        path.write_text(cleaned + "\n")
    else:
        path.unlink()
    click.echo(f"  removed booster block from {label}")


# ---------------------------------------------------------------------------
# Verbosity helpers
# ---------------------------------------------------------------------------

_VERBOSITY_INSTRUCTIONS: dict[str, str] = {
    "lite": (
        "Prefer terse responses. Skip filler phrases. Lead with the result. "
        "Use code over prose where possible."
    ),
    "full": (
        "Be concise. No filler. No preamble. State results directly. "
        "One sentence per idea. Code examples over explanations."
    ),
    "ultra": (
        "Telegraphic brevity. Fragments OK. No filler. No summaries. "
        "Output only what changes. Skip all ceremony."
    ),
}

_VERBOSITY_START = "<!-- booster-verbosity:start -->"
_VERBOSITY_END = "<!-- booster-verbosity:end -->"

_INSTRUCTION_FILES = [
    ("CLAUDE.md", "CLAUDE.md"),
    ("AGENTS.md", "AGENTS.md"),
    (".cursorrules", ".cursorrules"),
    (".windsurfrules", ".windsurfrules"),
    (".aider.conf.yml", ".aider.conf.yml"),
]


def _get_instruction_files(root: Path) -> list[tuple[Path, str]]:
    """Return (path, label) for instruction files that exist under root."""
    found = []
    for filename, label in _INSTRUCTION_FILES:
        p = root / filename
        if p.exists():
            found.append((p, label))
    return found


def _remove_verbosity_block(path: Path) -> None:
    """Remove the <!-- booster-verbosity:start/end --> block from path."""
    if not path.exists():
        return
    text = path.read_text()
    start = text.find(_VERBOSITY_START)
    end = text.find(_VERBOSITY_END)
    if start == -1 or end == -1:
        return
    end += len(_VERBOSITY_END)
    cleaned = (text[:start].rstrip() + "\n" + text[end:].lstrip()).strip()
    if cleaned:
        path.write_text(cleaned + "\n")
    else:
        path.unlink()


def _append_verbosity_block(path: Path, mode: str) -> None:
    """Write the verbosity block for mode into path, replacing any existing one."""
    _remove_verbosity_block(path)
    instruction = _VERBOSITY_INSTRUCTIONS[mode]
    block = f"{_VERBOSITY_START}\n{instruction}\n{_VERBOSITY_END}"
    existing = path.read_text() if path.exists() else ""
    sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
    path.write_text(existing + sep + block + "\n")


def _scrub_mcp_secret(root: Path) -> None:
    """Remove a literal BOOSTER_SECRET from .mcp.json (older inits wrote it there).

    .mcp.json is often committed; the secret lives in .booster/.secret (0600).
    mcp_server only compares BOOSTER_SECRET when it is set, so leaving it out of
    .mcp.json changes nothing at runtime. Set it via the shell env if wanted.
    """
    mcp_path = root / ".mcp.json"
    if not mcp_path.exists():
        return
    data = json.loads(mcp_path.read_text())
    env = data.get("mcpServers", {}).get("agent-booster", {}).get("env", {})
    if env.pop("BOOSTER_SECRET", None) is None:
        return
    mcp_path.write_text(json.dumps(data, indent=2) + "\n")


def _install_hook(root: Path) -> None:
    hooks_dir = root / ".claude" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    (hooks_dir / "booster-gate.py").write_text(_GATE_SCRIPT)
    (hooks_dir / "booster-grep-nudge.py").write_text(_GREP_NUDGE_SCRIPT)
    (hooks_dir / "booster-route.py").write_text(_ROUTE_SCRIPT)
    (hooks_dir / "booster-agent-inject.py").write_text(_AGENT_INJECT_SCRIPT)
    (hooks_dir / "booster-session-start.py").write_text(_SESSION_START_SCRIPT)
    (hooks_dir / "booster-stop.py").write_text(_STOP_SCRIPT)
    click.echo(f"  wrote .claude/hooks/booster-gate.py (Read gate)")
    click.echo(f"  wrote .claude/hooks/booster-grep-nudge.py (Grep nudge)")
    click.echo(f"  wrote .claude/hooks/booster-route.py (route_model on every turn)")
    click.echo(f"  wrote .claude/hooks/booster-agent-inject.py (Agent prompt injection)")
    click.echo(f"  wrote .claude/hooks/booster-session-start.py (auto-start daemon on session open)")
    click.echo(f"  wrote .claude/hooks/booster-stop.py (output token capture on session end)")

    settings_path = root / ".claude" / "settings.json"
    settings: dict = {}
    if settings_path.exists():
        settings = json.loads(settings_path.read_text())

    hooks = settings.setdefault("hooks", {})

    # Migrate: remove any old absolute-path or relative-path hook entries so we don't accumulate duplicates
    _hooks_dir = root / ".claude" / "hooks"
    for section_key in ("PreToolUse", "UserPromptSubmit", "SessionStart", "Stop"):
        section = hooks.get(section_key, [])
        for group in section:
            group["hooks"] = [
                e for e in group.get("hooks", [])
                if not (
                    str(_hooks_dir) in e.get("command", "") or
                    e.get("command", "").startswith("python3 .claude/hooks/booster") or
                    _is_legacy_booster_command(e.get("command", ""))
                )
            ]
        hooks[section_key] = [group for group in section if group.get("hooks")]
    pre = hooks.setdefault("PreToolUse", [])

    def _has(matcher: str, cmd: str) -> bool:
        return any(
            h.get("matcher") == matcher
            and any(e.get("command") == cmd for e in h.get("hooks", []))
            for h in pre
        )

    hook_cmd = _hook_command(root)
    grep_cmd = _grep_hook_command(root)
    route_cmd = _route_hook_command(root)
    agent_cmd = _agent_inject_command(root)
    session_cmd = _session_start_command(root)
    stop_cmd = _stop_command(root)

    if not _has("Read", hook_cmd):
        pre.append({"matcher": "Read", "hooks": [{"type": "command", "command": hook_cmd}]})
    if not _has("Grep", grep_cmd):
        pre.append({"matcher": "Grep", "hooks": [{"type": "command", "command": grep_cmd}]})
    if not _has("Agent", agent_cmd):
        pre.append({"matcher": "Agent", "hooks": [{"type": "command", "command": agent_cmd}]})

    ups = hooks.setdefault("UserPromptSubmit", [])
    if not any(e.get("command") == route_cmd for h in ups for e in h.get("hooks", [])):
        ups.append({"hooks": [{"type": "command", "command": route_cmd}]})

    session_start = hooks.setdefault("SessionStart", [])
    if not any(e.get("command") == session_cmd for h in session_start for e in h.get("hooks", [])):
        session_start.append({"hooks": [{"type": "command", "command": session_cmd, "async": True}]})

    stop_hooks = hooks.setdefault("Stop", [])
    if not any(e.get("command") == stop_cmd for h in stop_hooks for e in h.get("hooks", [])):
        stop_hooks.append({"hooks": [{"type": "command", "command": stop_cmd}]})

    _BOOSTER_TOOLS = [
        "mcp__agent-booster__search_context",
        "mcp__agent-booster__smart_read",
        "mcp__agent-booster__get_symbols",
        "mcp__agent-booster__route_model",
    ]
    perms = settings.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])
    for tool in _BOOSTER_TOOLS:
        if tool not in allow:
            allow.append(tool)

    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    click.echo(f"  updated {settings_path.relative_to(root)}")

    # Generate BOOSTER_SECRET for the MCP server
    import secrets as _secrets
    booster_dir = root / ".booster"
    booster_dir.mkdir(exist_ok=True)
    secret_file = booster_dir / ".secret"
    if not secret_file.exists():
        token = _secrets.token_hex(32)
        secret_file.write_text(token)
        secret_file.chmod(0o600)
        click.echo(f"  generated .booster/.secret (BOOSTER_SECRET)")
    _scrub_mcp_secret(root)


def _remove_hook(root: Path) -> None:
    hooks_dir = root / ".claude" / "hooks"
    for name in HOOK_SCRIPT_NAMES:
        f = hooks_dir / name
        if f.exists():
            f.unlink()
            click.echo(f"  removed .claude/hooks/{name}")

    settings_path = root / ".claude" / "settings.json"
    if not settings_path.exists():
        return
    settings = json.loads(settings_path.read_text())

    pre = settings.get("hooks", {}).get("PreToolUse", [])
    settings["hooks"]["PreToolUse"] = [
        h for h in pre
        if not any(is_booster_hook_command(e.get("command", "")) for e in h.get("hooks", []))
    ]
    ups = settings.get("hooks", {}).get("UserPromptSubmit", [])
    settings["hooks"]["UserPromptSubmit"] = [
        h for h in ups
        if not any(is_booster_hook_command(e.get("command", "")) for e in h.get("hooks", []))
    ]
    session_start = settings.get("hooks", {}).get("SessionStart", [])
    settings["hooks"]["SessionStart"] = [
        h for h in session_start
        if not any(is_booster_hook_command(e.get("command", "")) for e in h.get("hooks", []))
    ]
    stop_hooks = settings.get("hooks", {}).get("Stop", [])
    settings["hooks"]["Stop"] = [
        h for h in stop_hooks
        if not any(is_booster_hook_command(e.get("command", "")) for e in h.get("hooks", []))
    ]

    _BOOSTER_TOOLS = [
        "mcp__agent-booster__search_context",
        "mcp__agent-booster__smart_read",
        "mcp__agent-booster__get_symbols",
        "mcp__agent-booster__route_model",
    ]
    allow = settings.get("permissions", {}).get("allow", [])
    settings.setdefault("permissions", {})["allow"] = [t for t in allow if t not in _BOOSTER_TOOLS]

    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    click.echo(f"  updated {settings_path.relative_to(root)}")
