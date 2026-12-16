"""Ownership-aware editor hook setup. Never rewrite invalid user configuration."""
import json
import os
import shlex
import subprocess

from conduct_cli.tool_adapters import ADAPTERS
from conduct_cli.tool_config import edit_document

MODULE = "conduct_cli.hooks.editors"
EVENTS = {
    "cursor": {"preToolUse": "pre", "postToolUse": "post", "postToolUseFailure": "failure"},
    "windsurf": {f"{phase}_{event}": phase for phase in ("pre", "post")
                 for event in ("read_code", "write_code", "run_command", "mcp_tool_use")},
}


def owned(entry, surface):
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
        return False
    try:
        argv = shlex.split(entry["command"])
    except ValueError:
        return False
    return len(argv) == 5 and argv[1:4] == ["-m", MODULE, surface] and argv[4] in {"pre", "post", "failure"}


def configure(surface, python, remove=False):
    root = ADAPTERS[surface].root()
    if not root.is_dir():
        return False
    path = root / "hooks.json"
    # edit_document refuses symlinks/oversized files, writes atomically and
    # honours setup --dry-run previews and backups.
    with edit_document(path) as config:
        if not isinstance(config.get("hooks", {}), dict):
            raise ValueError("Invalid hook configuration")
        had_hooks = "hooks" in config
        before = json.dumps(config, sort_keys=True)
        hooks = config.setdefault("hooks", {})
        removed = False
        for event, mode in EVENTS[surface].items():
            entries = hooks.get(event, [])
            if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
                raise ValueError("Invalid hook entries")
            kept = [e for e in entries if not owned(e, surface)]
            removed |= len(kept) != len(entries)
            if not remove:
                argv = [python, "-m", MODULE, surface, mode]
                command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
                entry = {"command": command}
                if surface == "cursor":
                    entry.update(timeout=25, failClosed=mode == "pre")
                else:
                    entry["powershell"] = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
                kept.append(entry)
            if kept:
                hooks[event] = kept
            else:
                hooks.pop(event, None)
        if not hooks and (not had_hooks or (remove and removed)):
            config.pop("hooks", None)
        if surface == "cursor" and not remove:
            config.setdefault("version", 1)
        return json.dumps(config, sort_keys=True) != before


def install():
    from .hooks import _best_python
    from .tool_lifecycle import disabled
    for surface in EVENTS:
        try:
            if disabled(surface):
                continue
            if configure(surface, _best_python()):
                print(f"  {surface} hooks configured; live verification pending (restart the editor)")
        except (OSError, ValueError, TimeoutError):
            print(f"  {surface} hook configuration could not be updated; left unchanged")
