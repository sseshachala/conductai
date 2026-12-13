"""Run harmless canaries through a client's installed pre-tool hook (#2696).

The exact Conduct-owned hook command from the client's configuration is run
with a synthetic pre-tool payload, the same way the client would run it. The
hook only evaluates policy; the canary names a path that does not exist and
no tool, model or provider is invoked.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from conduct_cli.config_documents import read_document
from conduct_cli.tool_adapters import ADAPTERS
from . import verify_constants as C


def new_session():
    """A reserved-shape UUID the API recognises as a verification canary."""
    tail = uuid.uuid4().hex
    return f"{C.VERIFY_SESSION_PREFIX}{tail[8:12]}-4{tail[13:16]}-a{tail[17:20]}-{tail[20:32]}"


def hook_argv(tool):
    """argv of the Conduct-owned pre-tool hook, or None when none is installed."""
    from .tool_lifecycle import _split_command, owned_hook
    spec = C.CANARY_HOOKS.get(tool)
    if spec is None:
        return None
    filename, event = spec
    hooks = read_document(ADAPTERS[tool].root() / filename).get("hooks", {})
    groups = hooks.get(event, []) if isinstance(hooks, dict) else []
    for group in groups if isinstance(groups, list) else []:
        nested = isinstance(group, dict) and tool in {"claude-code", "codex"}
        for entry in (group.get("hooks", []) if nested else [group]):
            if not isinstance(entry, dict) or not owned_hook(entry, tool):
                continue
            if tool == "copilot-cli":
                argv = [entry.get("exec", "")] + list(entry.get("args", []))
                return argv if argv[3:4] == ["pre"] else None
            try:
                argv = _split_command(entry["command"])
            except (KeyError, ValueError):
                continue
            if tool in {"cursor", "windsurf"} and argv[-1:] != ["pre"]:
                continue
            if tool in {"claude-code", "codex"} and (argv[-1:] == ["post"] or any(
                    part.endswith(("posttooluse", "session_usage")) for part in argv)):
                continue
            return argv
    return None


def payload(tool, session, tool_use_id, path):
    """The client's own pre-tool payload shape for a read of ``path``."""
    if tool in {"claude-code", "codex"}:
        return {"hook_event_name": "PreToolUse", "session_id": session, "tool_use_id": tool_use_id,
                "tool_name": "Read", "tool_input": {"file_path": path}}
    if tool == "copilot-cli":
        return {"sessionId": session, "toolName": "view", "toolArgs": {"path": path}}
    if tool == "cursor":
        return {"conversation_id": session, "tool_name": "Read", "tool_input": {"file_path": path}}
    if tool == "windsurf":
        return {"agent_action_name": "pre_read_code", "trajectory_id": session,
                "tool_info": {"file_path": path}}
    raise ValueError("Unsupported canary client")


def _environment(tool):
    env = {key: value for key, value in os.environ.items() if key not in C.CONFLICTING_ENV}
    env.update(C.SURFACE_ENV.get(tool, {}))
    return env


def decision(tool, returncode, stdout):
    """Map the client's hook protocol to allow / block / error."""
    if tool == "copilot-cli":
        try:
            result = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
        except ValueError:
            return "error"
        if returncode:
            return "error"
        if result.get("permissionDecision") != "deny":
            return "allow"
        reason = str(result.get("permissionDecisionReason", ""))
        # The wrapper forwards Guard's own "[ConductGuard] ..." deny text (#2687);
        # older wrappers used a generic "blocked this tool call" reason.
        from conduct_cli.hooks.deny_reason import PREFIX
        return "block" if reason.startswith(PREFIX) or "blocked this tool call" in reason else "error"
    if tool == "cursor" and returncode in (0, 2):
        try:
            result = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
        except ValueError:
            result = {}
        if result.get("permission") in ("allow", "deny"):
            return "allow" if result["permission"] == "allow" else "block"
    return {0: "allow", 2: "block"}.get(returncode, "error")


def run_hook(tool, argv, data):
    """Run the hook once; never raises. Returns {"decision", "returncode"}."""
    executable = argv[0] if argv else ""
    if not executable or not (Path(executable).exists() or shutil.which(executable)):
        return {"decision": "error", "returncode": None, "detail": "hook_interpreter_missing"}
    try:
        result = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True,
                                timeout=C.HOOK_TIMEOUT_SECONDS, env=_environment(tool))
    except subprocess.TimeoutExpired:
        return {"decision": "error", "returncode": None, "detail": "hook_timeout"}
    except OSError:
        return {"decision": "error", "returncode": None, "detail": "hook_not_runnable"}
    return {"decision": decision(tool, result.returncode, result.stdout),
            "returncode": result.returncode}


def run_canaries(tool, argv, session):
    """Run the benign read (expect allow) then the canary read (expect block)."""
    nonce = uuid.uuid4().hex
    results = {}
    for kind, template, expected in (("allow", C.ALLOW_TEMPLATE, "allow"),
                                     ("block", C.BLOCK_TEMPLATE, "block")):
        tool_use_id = f"conduct-verify-{kind}-{nonce[:12]}"
        outcome = run_hook(tool, argv, payload(tool, session, tool_use_id, template.format(nonce=nonce)))
        outcome.update(expected=expected, tool_use_id=tool_use_id,
                       passed=outcome["decision"] == expected)
        results[kind] = outcome
    return results
