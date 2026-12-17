"""Manage only Conduct-owned entries; every edit is scoped and repeatable."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess

from conduct_cli.approval_constants import APPROVAL_HOOK_TIMEOUT_SEC
from conduct_cli.deployment import is_hosted_mcp_move, resolve
from conduct_cli.mcp_client_config import dynamic_entry, entry_endpoint, managed_entry
from conduct_cli.tool_adapters import ADAPTERS, CONDUCT_MCP_KEY, LEGACY_MCP_KEYS
from conduct_cli.tool_config import edit_document
from . import shared

MODULES = {"conduct_cli.hooks.pretooluse", "conduct_cli.hooks.posttooluse",
           "conduct_cli.hooks.stop", "conduct_cli.hooks.precompact",
           "conduct_cli.hooks.session_start", "conduct_cli.hooks.session_usage"}


def disabled(tool):
    path = Path.home() / ".conduct" / "disabled-tools.json"
    if not path.exists():
        return False
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("Invalid disabled-tool configuration")
    return data.get(tool) is True


def _command(argv):
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def _split_command(command, windows=None):
    windows = os.name == "nt" if windows is None else windows
    argv = shlex.split(command, posix=not windows)
    return [arg[1:-1] if windows and len(arg) >= 2 and arg[0] == arg[-1] == '"'
            else arg for arg in argv]


def owned_hook(entry, tool):
    if not isinstance(entry, dict):
        raise ValueError("Invalid hook entry")
    args = entry.get("args")
    if tool == "copilot-cli" and isinstance(args, list):
        return len(args) == 4 and args[:2] == ["-m", "conduct_cli.hooks.copilot"] and args[2] in {
            "pre", "post", "failure", "session-start", "session-end"}
    command = entry.get("command", "")
    if not isinstance(command, str):
        return False
    if tool in {"cursor", "windsurf"}:
        from .editor_setup import owned
        return owned(entry, tool)
    try:
        argv = _split_command(command)
    except ValueError:
        return False
    if command == "conductguard-post":
        return True
    if len(argv) >= 3 and argv[1] == "-m" and argv[2] in MODULES:
        return len(argv) == 3 or (argv[2] == "conduct_cli.hooks.session_usage"
                                 and len(argv) == 4 and argv[3] == tool)
    roots = [Path.home() / ".conduct", Path.home() / ".conductguard", shared.GUARD_DIR]
    scripts = {str(root / name) for root in roots for name in (
        "hook.py", "guard-stop.py", "guard-precompact.py", "guard-session-start.py")}
    return len(argv) in {2, 3} and argv[1] in scripts and (len(argv) == 2 or argv[2] == "post")


def hook_config_path(tool):
    """The file that holds this client's hook entries."""
    return ADAPTERS[tool].root() / ("settings.json" if tool == "claude-code" else
                                    "hooks/conduct-guard.json" if tool == "copilot-cli" else "hooks.json")


def configure_hooks(tool, python, hook_path=None, remove=False):
    adapter = ADAPTERS[tool]
    if adapter.hooks is None or not adapter.root().is_dir():
        return False
    if tool in {"cursor", "windsurf"}:
        from .editor_setup import configure
        return configure(tool, python, remove=remove)
    path = hook_config_path(tool)
    if remove and not path.exists():
        return False
    with edit_document(path) as document:
        had_hooks = "hooks" in document
        hooks = document.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError("Invalid hook map")
        before = json.dumps(document, sort_keys=True)
        owned_before = sum(owned_hook(entry, tool) for entry in _hook_entries(hooks, tool))
        if tool == "copilot-cli":
            modes = {"preToolUse": "pre", "postToolUse": "post", "postToolUseFailure": "failure",
                     "sessionStart": "session-start", "sessionEnd": "session-end"}
        else:
            modes = {"PreToolUse": "pre", "PostToolUse": "post", "SessionStart": "usage",
                     "Stop": "usage", "SessionEnd": "usage"}
        for event in sorted(set(hooks) | set(modes)):
            groups = hooks.get(event, [])
            if not isinstance(groups, list):
                raise ValueError("Invalid hook groups")
            kept = []
            for group in groups:
                if not isinstance(group, dict):
                    raise ValueError("Invalid hook group")
                if tool == "copilot-cli":
                    if not owned_hook(group, tool):
                        kept.append(group)
                else:
                    commands = group.get("hooks", [])
                    if not isinstance(commands, list):
                        raise ValueError("Invalid hook commands")
                    def replace(entry):
                        if not owned_hook(entry, tool):
                            return False
                        if remove or modes.get(event) in {"pre", "post"}:
                            return True
                        argv = _split_command(entry.get("command", ""))
                        return len(argv) == 4 and argv[1:3] == ["-m", "conduct_cli.hooks.session_usage"] and argv[3] == tool
                    remaining = [entry for entry in commands if not replace(entry)]
                    if remaining:
                        kept.append({**group, "hooks": remaining})
                    elif not commands:
                        kept.append(group)
            if not remove and event in modes:
                mode = modes[event]
                if tool == "copilot-cli":
                    kept.append({"type": "command", "exec": python,
                                 "args": ["-m", "conduct_cli.hooks.copilot", mode, str(hook_path or shared.GUARD_DIR / "hook.py")],
                                 "timeoutSec": 30})
                else:
                    argv = [python, "-m", "conduct_cli.hooks.session_usage", tool] if mode == "usage" else (
                        [python, str(hook_path)] + (["post"] if mode == "post" else []) if hook_path else
                        [python, "-m", "conduct_cli.hooks.posttooluse" if mode == "post" else "conduct_cli.hooks.pretooluse"])
                    entry = {"type": "command", "command": _command(argv)}
                    if mode == "pre":
                        # Must exceed the approval wait, or the client kills the
                        # hook mid-wait and may let the tool run (#2687).
                        entry["timeout"] = APPROVAL_HOOK_TIMEOUT_SEC
                    kept.append({**({"matcher": ".*"} if mode != "usage" else {}), "hooks": [entry]})
                    if tool == "claude-code" and event == "Stop":
                        stop = shared.GUARD_DIR / "guard-stop.py"
                        if stop.exists() and not any(owned_hook(entry, tool) and "guard-stop.py" in entry.get("command", "")
                                                     for group in kept for entry in group.get("hooks", [])):
                            kept.insert(0, {"hooks": [{"type": "command", "command": _command([python, str(stop)])}]})
            if kept:
                hooks[event] = kept
            else:
                hooks.pop(event, None)
        if not hooks and (not had_hooks or (remove and owned_before)):
            document.pop("hooks", None)  # emptied by removing only Conduct's entries
        if tool == "copilot-cli" and not remove:
            document.setdefault("version", 1)
        return before != json.dumps(document, sort_keys=True)


def _hook_entries(hooks, tool):
    for groups in hooks.values():
        for group in groups if isinstance(groups, list) else ():
            if not isinstance(group, dict):
                continue
            if tool == "copilot-cli":
                yield group
            else:
                commands = group.get("hooks", [])
                yield from (entry for entry in commands if isinstance(entry, dict)) if isinstance(commands, list) else ()


def owned_mcp(entry, endpoint):
    if not isinstance(entry, dict):
        return False
    if dynamic_entry(entry, endpoint):
        return True
    if entry.get("command") in {"conduct-mcp", "conductguard-mcp"}:
        return True
    args = entry.get("args")
    if entry.get("command") == "npx" and isinstance(args, list):
        return len(args) == 5 and args[:3] == ["-y", "mcp-remote", endpoint] and args[3] == "--header" and (
            isinstance(args[4], str) and args[4].startswith("Authorization: Bearer cond_agt_"))
    headers = entry.get("headers", {})
    return entry.get("url") == endpoint and isinstance(headers, dict) and any(
        key.lower() == "authorization" and isinstance(value, str) and value.startswith("Bearer cond_agt_")
        for key, value in headers.items())


def _endpoint(entry):
    return entry_endpoint(entry)


def ours_mcp(entry, endpoint):
    """Owned for this endpoint, or a managed entry left on the pre-#2360 hosted MCP host."""
    return owned_mcp(entry, endpoint) or (managed_mcp(entry) and is_hosted_mcp_move(_endpoint(entry), endpoint))


def managed_mcp(entry):
    """Recognize managed credentials when switching the selected deployment."""
    if not isinstance(entry, dict):
        return False
    endpoint = entry_endpoint(entry)
    return owned_mcp(entry, endpoint) if isinstance(endpoint, str) else (
        entry.get("command") in {"conduct-mcp", "conductguard-mcp"})


def _drop_shadowing(servers, endpoint):
    """Delete managed entries from a narrower scope: Claude Code prefers project/local over user
    scope, so a stale copy of the credential shadows the one `guard sync` keeps fresh."""
    stale = [key for key in (CONDUCT_MCP_KEY, *LEGACY_MCP_KEYS) if ours_mcp(servers.get(key), endpoint)]
    for key in stale:
        del servers[key]
    return bool(stale)


def configure_mcp(tool, config, remove=False, project=None):
    selected = resolve(config)
    token = config.get("agent_token", "")
    if not remove and not token.startswith("cond_agt_"):
        raise ValueError("A Conduct agent credential is required")
    changed = False
    adapter = ADAPTERS[tool]
    for source in adapter.mcp_sources(project):
        if source.scope == "legacy-user" and not source.path.exists():
            continue
        if not source.path.exists() and (remove or source.scope != "user" or not adapter.root().is_dir()):
            continue
        with edit_document(source.path) as document:
            had_servers = source.key in document
            servers = document.setdefault(source.key, {})
            if not isinstance(servers, dict):
                raise ValueError("Invalid MCP server map")
            removed = False
            for key in (CONDUCT_MCP_KEY, *LEGACY_MCP_KEYS):
                prior = servers.get(key)
                if prior is not None and ours_mcp(prior, selected.mcp) and (remove or key in LEGACY_MCP_KEYS):
                    del servers[key]
                    changed = removed = True
                elif prior is not None and key in LEGACY_MCP_KEYS and not remove and CONDUCT_MCP_KEY not in servers:
                    servers[CONDUCT_MCP_KEY] = servers.pop(key)  # rename; ownership checks below still apply
                    changed = True
            if not remove and source.scope == "project":
                changed |= _drop_shadowing(servers, selected.mcp)
            if not remove and source.scope == "user" and tool == "claude-code":
                projects = document.get("projects")
                for scoped in (projects.values() if isinstance(projects, dict) else ()):
                    local = scoped.get("mcpServers") if isinstance(scoped, dict) else None
                    if isinstance(local, dict):
                        changed |= _drop_shadowing(local, selected.mcp)
            if not remove and source.scope == "user":
                key = CONDUCT_MCP_KEY
                entry = managed_entry(selected.mcp)
                prior = servers.get(key)
                if prior is not None and prior != entry and not managed_mcp(prior):
                    raise ValueError("User-owned MCP override; left unchanged")
                if prior != entry:
                    servers[key] = entry
                    changed = True
            if not servers and (not had_servers or removed):
                # Conduct's entry was the only one: leave the file as the user had it.
                document.pop(source.key, None)
    return changed


def run(args):
    tool = args.tool
    config = shared._require_guard_config()
    if args.action == "verify":
        from .tool_report import render_verify
        from .tool_verify import verify
        report = verify(tool, config, project=args.project, run=getattr(args, "canary", True),
                        wait=getattr(args, "wait", None) or 20)
        print(json.dumps(report, indent=2) if getattr(args, "json", False) else render_verify(report))
        if getattr(args, "strict", False) and not report["enforcement_verified"]:
            raise SystemExit(1)
        return
    remove = args.action in {"disable", "remove"}
    if not remove and not ADAPTERS[tool].root().is_dir():
        # Every writer skips a missing client folder, so nothing would be written.
        from conduct_cli.config_constants import TOOL_NOT_INSTALLED_MESSAGE
        raise SystemExit(TOOL_NOT_INSTALLED_MESSAGE.format(tool=tool, folder=ADAPTERS[tool].root()))
    if getattr(args, "dry_run", False):
        _preview(tool, config, remove, args.project)
        return
    from conduct_cli.tool_config import backup_changes, backup_directory
    state = Path.home() / ".conduct" / "disabled-tools.json"
    # Stop collectors and future automatic sync before removing configuration.
    with edit_document(state) as document:
        document[tool] = remove
    try:
        from .hooks import _best_python
        backup_dir = backup_directory(f"tool-{tool}")
        with backup_changes(backup_dir) as backups:
            configure_hooks(tool, _best_python(), remove=remove)
            configure_mcp(tool, config, remove=remove, project=args.project)
        configure_gateway(tool, config, remove=remove)
    except (OSError, ValueError, TimeoutError):
        raise SystemExit("Tool configuration could not be completed; fix the configuration and repeat the command.") from None
    print(f"{tool}: {'removed' if remove else 'configured'}. Restart the tool. Other entries and shared credentials are unchanged.")
    if backups:
        print(f"Previous versions of the changed files: {backup_dir} (manifest.json maps each file)")
    if not remove:
        print(f"Next: restart {tool}, then run `conduct guard tool verify --tool {tool}` to prove enforcement.")


def _preview(tool, config, remove, project):
    from conduct_cli.tool_config import preview_changes
    from .hooks import _best_python
    from .tool_report import render_preview
    try:
        with preview_changes() as changes:
            configure_hooks(tool, _best_python(), remove=remove)
            configure_mcp(tool, config, remove=remove, project=project)
    except (OSError, ValueError, TimeoutError):
        raise SystemExit("Tool configuration could not be previewed; fix the configuration and repeat the command.") from None
    print(render_preview(tool, changes, remove))


def configure_gateway(tool, config, remove=False):
    selected = resolve(config)
    if tool == "codex" and remove:
        path = ADAPTERS[tool].root() / "config.toml"
        if path.exists():
            with edit_document(path) as document:
                providers = document.get("model_providers", {})
                prior = providers.get("conduct", {})
                if (isinstance(prior, dict) and selected.gateway
                        and prior.get("base_url") == selected.gateway.rstrip("/") + "/openai/v1"
                        and prior.get("env_key") == "CONDUCT_GATEWAY_TOKEN"):
                    del providers["conduct"]
                    if document.get("model_provider") == "conduct":
                        saved = Path.home() / ".conduct" / "codex-provider.json"
                        previous = json.loads(saved.read_text()).get("previous") if saved.exists() else None
                        if isinstance(previous, str):
                            document["model_provider"] = previous
                        else:
                            document.pop("model_provider", None)
    if not remove and selected.gateway:
        from .gateway import _configure_codex_proxy, _write_proxy_env
        if tool == "codex":
            _configure_codex_proxy(selected.gateway)
        if tool in {"claude-code", "codex", "copilot-cli"}:
            _write_proxy_env(config["agent_token"], selected.gateway)
    if remove:
        from .gateway import _write_private_env, SHELL_RC_MARKER
        for name in ("env", "env.ps1"):
            path = Path.home() / ".conduct" / name
            if path.exists():
                content = path.read_text(encoding="utf-8")
                if content.startswith(SHELL_RC_MARKER):
                    _write_private_env(path, content)
