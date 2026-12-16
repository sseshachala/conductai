"""Guard CLI: hooks."""
from __future__ import annotations

from pathlib import Path
import sys

from conduct_cli import hook_runtime_constants as _C
from . import shared as _guard_shared


_THIN_LAUNCHERS = {
    "pretooluse": (
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"_WRITER = '{_C.WRITER_VERSION_PLACEHOLDER}'\n"
        "def _vt(text):\n"
        "    out = []\n"
        "    for part in text.split('.')[:3]:\n"
        "        digits = ''\n"
        "        for ch in part:\n"
        "            if not ch.isdigit(): break\n"
        "            digits += ch\n"
        "        out.append(int(digits or 0))\n"
        "    return tuple(out)\n"
        "def _skew():\n"
        "    # #2687: an interpreter left on an older conduct-cli runs old hook code.\n"
        "    try:\n"
        "        if not _WRITER[:1].isdigit(): return\n"
        "        from importlib.metadata import version\n"
        f"        have = version('{_C.DIST_NAME}')\n"
        "        if _vt(have) < _vt(_WRITER):\n"
        "            sys.stderr.write('[ConductGuard] hook runtime is conduct-cli %s but setup wrote %s; '\n"
        f"                             'run: {_C.FIX_COMMAND}\\n' % (have, _WRITER))\n"
        "    except Exception:\n"
        "        pass\n"
        "def _fail(reason):\n"
        "    # #2686: a pre-tool hook that cannot run follows fail_mode (default fail_closed).\n"
        "    mode = 'fail_closed'\n"
        "    try:\n"
        "        import json, os\n"
        f"        with open(os.path.join(os.path.expanduser('~'), {_C.CONFIG_RELATIVE_PATH!r})) as fh:\n"
        "            mode = json.load(fh).get('fail_mode') or mode\n"
        "    except Exception:\n"
        "        pass\n"
        "    if mode == 'fail_open':\n"
        f"        sys.stderr.write({_C.LAUNCHER_FAIL_OPEN_MESSAGE!r} % reason)\n"
        "        sys.exit(0)\n"
        f"    msg = {_C.LAUNCHER_FAIL_CLOSED_MESSAGE!r} % reason\n"
        "    sys.stdout.write(msg); sys.stderr.write(msg)\n"
        "    sys.exit(2)\n"
        "_cmd = sys.argv[1] if len(sys.argv) > 1 else ''\n"
        "if _cmd == 'post':\n"
        "    try:\n        from conduct_cli.hooks.posttooluse import main; main()\n"
        "    except (ImportError, ModuleNotFoundError): sys.exit(0)\n"
        "elif _cmd == 'drain':\n"
        "    try:\n        from conduct_cli.hooks.base import run_drain_daemon; run_drain_daemon()\n"
        "    except (ImportError, ModuleNotFoundError): sys.exit(0)\n"
        "else:\n"
        "    _skew()\n"
        "    try:\n        from conduct_cli.hooks.pretooluse import main\n"
        "    except (ImportError, ModuleNotFoundError):\n"
        "        _fail('conduct-cli is not installed for %s' % sys.executable)\n"
        "    try:\n        main()\n"
        "    except SystemExit:\n        raise\n"
        "    except Exception as exc:\n"
        "        _fail('hook error (%s)' % type(exc).__name__)\n"
    ),
    "posttooluse": (
        "#!/usr/bin/env python3\n"
        "try:\n    from conduct_cli.hooks.posttooluse import main; main()\n"
        "except (ImportError, ModuleNotFoundError): import sys; sys.exit(0)\n"
    ),
    "stop": (
        "#!/usr/bin/env python3\n"
        "try:\n    from conduct_cli.hooks.stop import main; main()\n"
        "except (ImportError, ModuleNotFoundError): import sys; sys.exit(0)\n"
    ),
    "precompact": (
        "#!/usr/bin/env python3\n"
        "try:\n    from conduct_cli.hooks.precompact import main; main()\n"
        "except (ImportError, ModuleNotFoundError): import sys; sys.exit(0)\n"
    ),
    "session-start": (
        "#!/usr/bin/env python3\n"
        "try:\n    from conduct_cli.hooks.session_start import main; main()\n"
        "except (ImportError, ModuleNotFoundError): import sys; sys.exit(0)\n"
    ),
}


def _is_thin_launcher(path: Path) -> bool:
    try:
        text = path.read_text()
        return "from conduct_cli.hooks." in text
    except Exception:
        return False


def _best_python() -> str:
    """Interpreter written into hook commands.

    The interpreter running this CLI, because it is the one that has this
    conduct-cli installed. Picking the newest interpreter on PATH (the old
    behavior) left hooks on whatever conduct-cli that interpreter had (#2687).
    The PATH scan is only a fallback for embedded runtimes without one."""
    if sys.executable:
        return sys.executable
    import shutil
    for candidate in ("python3.13", "python3.12", "python3.11", "python3.10"):
        found = shutil.which(candidate)
        if found:
            return found
    return sys.executable


def _write_hook(path: Path) -> None:
    """Write a thin launcher to path (or legacy template for backward compat), then validate.

    Thin launcher (new default):
        #!/usr/bin/env python3
        from conduct_cli.hooks.pretooluse import main; main()

    If conduct_cli.hooks is not importable (e.g. editable install not set up),
    falls back to writing the full template so hooks still work.
    On syntax failure: restores previous hook (or writes a safe stub) so the
    system is never left without a working hook file.
    """
    import py_compile
    backup = None
    if path.exists():
        backup = path.read_text()
    path.parent.mkdir(parents=True, exist_ok=True)

    from .hook_runtime import running_version
    content = _THIN_LAUNCHERS["pretooluse"].replace(_C.WRITER_VERSION_PLACEHOLDER, running_version())

    path.write_text(content)
    path.chmod(0o755)
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as exc:
        if backup is not None:
            path.write_text(backup)
        else:
            path.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n")
        raise RuntimeError(
            f"hook.py failed syntax check — previous hook restored.\n{exc}"
        ) from exc


def _write_session_hook(path: Path, launcher_key: str) -> None:
    content = _THIN_LAUNCHERS[launcher_key]
    path.write_text(content)
    path.chmod(0o755)


def _install_session_hooks() -> None:
    from conduct_cli.tool_adapters import ADAPTERS
    from conduct_cli.tool_config import edit_document
    from .hook_runtime import runs_script
    from .tool_lifecycle import disabled, _command
    if disabled("claude-code"):
        return
    python = _best_python()
    paths = {
        "PreCompact": ("guard-precompact.py", "precompact"),
        "SessionStart": ("guard-session-start.py", "session-start"),
    }
    for filename, launcher in [*paths.values(), ("guard-stop.py", "stop")]:
        _write_session_hook(_guard_shared.GUARD_DIR / filename, launcher)
    settings = ADAPTERS["claude-code"].root() / "settings.json"
    try:
        with edit_document(settings) as document:
            hooks = document.setdefault("hooks", {})
            if not isinstance(hooks, dict):
                raise ValueError("Invalid hook map")
            for event, (filename, _) in paths.items():
                entries = hooks.setdefault(event, [])
                if not isinstance(entries, list) or any(not isinstance(group, dict) for group in entries):
                    raise ValueError("Invalid hook groups")
                if any(not isinstance(group.get("hooks", []), list)
                       or any(not isinstance(entry, dict) for entry in group.get("hooks", []))
                       for group in entries):
                    raise ValueError("Invalid hook commands")
                script = str(_guard_shared.GUARD_DIR / filename)
                command = _command([python, script])
                # Same script under another interpreter counts as installed;
                # hook_runtime.reconcile moves it to this interpreter.
                if not any(runs_script(entry, script) for group in entries for entry in group.get("hooks", [])):
                    entries.append({"hooks": [{"type": "command", "command": command}]})
    except (OSError, ValueError, TimeoutError):
        print("Claude Code session hook configuration is invalid or unavailable; left unchanged.")


def _install_copilot_hooks(hook_path: Path) -> None:
    from .tool_lifecycle import configure_hooks, disabled
    from conduct_cli.tool_adapters import ADAPTERS
    if disabled("copilot-cli") or not _guard_shared._copilot_cli_installed():
        return
    ADAPTERS["copilot-cli"].root().mkdir(parents=True, exist_ok=True)
    try:
        changed = configure_hooks("copilot-cli", _best_python(), hook_path)
        print("Copilot CLI hooks registered." if changed else "Copilot CLI hooks already registered.")
    except (OSError, ValueError, TimeoutError):
        print("Copilot CLI hook configuration is invalid or unavailable; left unchanged.")


def _install_codex_hook(hook_path: Path) -> None:
    from .tool_lifecycle import configure_hooks, disabled
    if disabled("codex"):
        return
    try:
        changed = configure_hooks("codex", _best_python(), hook_path)
        print("Codex hooks registered." if changed else "Codex hooks already registered.")
    except (OSError, ValueError, TimeoutError):
        print("Codex hook configuration is invalid or unavailable; left unchanged.")


def _install_claude_hook(hook_path: Path) -> None:
    from .tool_lifecycle import configure_hooks, disabled
    from conduct_cli.tool_adapters import ADAPTERS
    if disabled("claude-code"):
        return
    ADAPTERS["claude-code"].root().mkdir(parents=True, exist_ok=True)
    try:
        changed = configure_hooks("claude-code", _best_python(), hook_path)
        print("Claude Code hooks registered." if changed else "Claude Code hooks already registered.")
    except (OSError, ValueError, TimeoutError):
        print("Claude Code hook configuration is invalid or unavailable; left unchanged.")


def _usage_lifecycle_hooks(hooks: dict, surface: str) -> bool:
    """Install independent usage hooks without replacing memory/user hooks."""
    import shlex
    import subprocess
    argv = [_best_python(), "-m", "conduct_cli.hooks.session_usage", surface]
    command = subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)
    changed = False
    for event in ("SessionStart", "Stop", "SessionEnd"):
        existing = hooks.get(event, [])
        kept = []
        for group in existing:
            commands = [hook for hook in group.get("hooks", [])
                        if "conduct_cli.hooks.session_usage" not in hook.get("command", "")]
            if commands:
                kept.append({**group, "hooks": commands})
        desired = [*kept, {"hooks": [{"type": "command", "command": command}]}]
        if existing != desired:
            hooks[event] = desired
            changed = True
    return changed
