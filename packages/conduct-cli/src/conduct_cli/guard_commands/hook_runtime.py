"""Keep Conduct hooks on the interpreter that runs this CLI (#2687).

Each AI client runs the hook command written into its configuration, for
example ``/opt/homebrew/bin/python3.11 ~/.conduct/hook.py``. That interpreter
imports whatever conduct-cli it has installed. Upgrading conduct-cli in
another interpreter leaves the hook on the old code, which in 0.14 - 0.19
honored an approval without consuming it.

``scan`` lists the interpreters in Conduct-owned hook entries and asks each
one for its conduct-cli version (argv list, short timeout, no shell).
``reconcile`` (``guard setup`` / ``sync``) points every owned entry at
``sys.executable``, which has this conduct-cli importable because it is
running it. ``status_lines`` (``guard status``) reports a mismatch with the
exact fix. Only owned entries change; everything else in the file is kept, and
writes go through the locked, atomic ``edit_document``.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, Iterator, Optional

from conduct_cli import hook_runtime_constants as C
from conduct_cli.tool_adapters import ADAPTERS
from conduct_cli.tool_config import edit_document


@dataclass(frozen=True)
class HookRuntime:
    tool: str
    interpreter: str
    version: Optional[str]   # None: conduct-cli missing, or the interpreter could not be run
    current: str             # version of the running CLI

    @property
    def stale(self) -> bool:
        return self.version != self.current

    @property
    def label(self) -> str:
        return C.TOOL_LABELS.get(self.tool, self.tool)


def running_version() -> str:
    try:
        from importlib.metadata import version
        return version(C.DIST_NAME)
    except Exception:  # noqa: BLE001 - metadata missing in an unusual install
        return "unknown"


def same_interpreter(left: str, right: str) -> bool:
    # abspath, not realpath: a venv's python is a symlink to the base
    # interpreter but sees different site-packages.
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


def hook_tools() -> list:
    return [tool for tool, adapter in ADAPTERS.items() if adapter.hooks is not None]


def _entries(tool: str, document: dict) -> Iterator[dict]:
    """Every Conduct-owned hook entry in one client's hook document."""
    from .tool_lifecycle import owned_hook
    hooks = document.get("hooks") if isinstance(document, dict) else None
    if not isinstance(hooks, dict):
        return
    nested = tool in {"claude-code", "codex"}
    for groups in hooks.values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            candidates = group.get("hooks", []) if nested and isinstance(group, dict) else [group]
            for entry in candidates if isinstance(candidates, list) else []:
                try:
                    if isinstance(entry, dict) and owned_hook(entry, tool):
                        yield entry
                except ValueError:
                    continue


def _argv(entry: dict) -> Optional[list]:
    from .tool_lifecycle import _split_command
    command = entry.get("command")
    if not isinstance(command, str):
        return None
    try:
        argv = _split_command(command)
    except ValueError:
        return None
    return argv if len(argv) >= 2 else None  # console scripts (conductguard-post) have no interpreter


def runs_script(entry: dict, script: str) -> bool:
    """True for ``<any interpreter> <script>``."""
    argv = _argv(entry)
    return bool(argv) and len(argv) == 2 and argv[1] == script


def _interpreter(entry: dict) -> Optional[str]:
    if isinstance(entry.get("args"), list):
        executable = entry.get("exec")
        return executable if isinstance(executable, str) and executable else None
    argv = _argv(entry)
    return argv[0] if argv else None


def _read(path: Path) -> Optional[dict]:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            return None
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def interpreters(tool: str) -> list:
    from .tool_lifecycle import hook_config_path
    document = _read(hook_config_path(tool))
    found: list = []
    for entry in _entries(tool, document or {}):
        interpreter = _interpreter(entry)
        if interpreter and not any(same_interpreter(interpreter, seen) for seen in found):
            found.append(interpreter)
    return found


def probe_version(interpreter: str) -> Optional[str]:
    """conduct-cli version importable by ``interpreter``, or None."""
    executable = interpreter if os.path.isfile(interpreter) else shutil.which(interpreter)
    if not executable:
        return None
    try:
        result = subprocess.run(
            [executable, "-c", C.PROBE_SCRIPT], capture_output=True, text=True,
            timeout=C.PROBE_TIMEOUT_SEC, cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    lines = (result.stdout or "").strip().splitlines()
    value = lines[-1].strip() if result.returncode == 0 and lines else ""
    return value if value and len(value) <= C.PROBE_MAX_CHARS and " " not in value else None


def scan(tools: Optional[list] = None, python: Optional[str] = None) -> list:
    python = python or sys.executable
    current = running_version()
    cache: dict = {}
    runtimes = []
    for tool in tools or hook_tools():
        for interpreter in interpreters(tool):
            if same_interpreter(interpreter, python):
                version: Optional[str] = current
            else:
                key = os.path.normcase(os.path.abspath(interpreter))
                if key not in cache:
                    cache[key] = probe_version(interpreter)
                version = cache[key]
            runtimes.append(HookRuntime(tool, interpreter, version, current))
    return runtimes


def _powershell(argv: list) -> str:
    return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)


def retarget(tool: str, python: str) -> bool:
    """Point every Conduct-owned hook entry of ``tool`` at ``python``."""
    from .tool_lifecycle import _command, hook_config_path
    path = hook_config_path(tool)
    if not path.is_file():
        return False
    changed = False
    with edit_document(path) as document:
        for entry in _entries(tool, document):
            if isinstance(entry.get("args"), list):
                executable = entry.get("exec")
                if not (isinstance(executable, str) and same_interpreter(executable, python)):
                    entry["exec"] = python
                    changed = True
                continue
            argv = _argv(entry)
            if not argv or same_interpreter(argv[0], python):
                continue
            argv[0] = python
            entry["command"] = _command(argv)
            if "powershell" in entry:
                entry["powershell"] = _powershell(argv)
            changed = True
    return changed


def _version_label(version: Optional[str]) -> str:
    return f"conduct-cli {version}" if version else f"conduct-cli {C.NOT_INSTALLED}"


def reconcile(before: Optional[list] = None, *, python: Optional[str] = None,
              echo: Callable[[str], None] = print) -> list:
    """Move every owned hook entry to ``python`` and report the moves.

    ``before`` is the ``scan`` taken before setup rewrote any entries, so the
    report names the interpreter and version the hooks were really using."""
    python = python or sys.executable
    current = running_version()
    before = scan(python=python) if before is None else before
    moved = []
    for tool in hook_tools():
        try:
            if not retarget(tool, python):
                continue
        except (OSError, ValueError, TimeoutError):
            echo(f"  {C.TOOL_LABELS.get(tool, tool)} hook runtime could not be updated; left unchanged.")
            continue
        moved.append(tool)
    for runtime in before:
        if runtime.stale and not same_interpreter(runtime.interpreter, python):
            echo(f"  {runtime.label} hook runtime: {runtime.interpreter} ({_version_label(runtime.version)})"
                 f" -> {python} ({_version_label(current)})")
    for tool in moved:
        if not any(r.tool == tool and r.stale for r in before):
            echo(f"  {C.TOOL_LABELS.get(tool, tool)} hooks now run {python}")
    return [runtime for runtime in before if runtime.stale]


def status_lines(runtimes: Optional[list] = None, python: Optional[str] = None) -> list:
    """Human lines for ``guard status``: one per stale runtime, else one summary line."""
    python = python or sys.executable
    runtimes = scan(python=python) if runtimes is None else runtimes
    if not runtimes:
        return ["Hook runtime:   no Conduct hooks installed"]
    stale = [runtime for runtime in runtimes if runtime.stale]
    if not stale:
        return [f"Hook runtime:   conduct-cli {runtimes[0].current} in every hook"]
    from .tool_lifecycle import _command
    lines = []
    for runtime in stale:
        lines.append(
            f"Hook runtime:   MISMATCH - {runtime.label} runs {runtime.interpreter} with "
            f"{_version_label(runtime.version)}; this CLI is {runtime.current} ({python})")
    lines.append(f"  Fix: {C.FIX_COMMAND}   (moves the hooks to {python})")
    current = stale[0].current
    requirement = C.DIST_NAME if current == "unknown" else f"{C.DIST_NAME}=={current}"
    for interpreter in sorted({r.interpreter for r in stale}):
        lines.append("  or:  " + _command([interpreter, "-m", "pip", "install", "--upgrade", requirement]))
    return lines


def scan_safely() -> list:
    """``scan`` for setup and sync: a failed check never stops them."""
    try:
        return scan()
    except Exception:  # noqa: BLE001
        return []


def reconcile_safely(before: Optional[list]) -> None:
    try:
        reconcile(before)
    except Exception as exc:  # noqa: BLE001 - report, never stop setup
        print(f"  Hook runtime check failed ({type(exc).__name__}); run `conduct guard status`.")
