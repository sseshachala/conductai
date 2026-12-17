"""Shared primitives for all ConductGuard hook modules.

Depends only on stdlib + psutil (a hard conduct-cli dep), so hooks work from a
bare `pip install conduct-cli` with no shell rc sourced.
"""
from __future__ import annotations

from conduct_cli.deployment import api_url as deployment_api_url
from conduct_cli.hooks.summary_redaction import redact_text
import base64
import hashlib
import json
import subprocess
import sys
import time
import urllib.request
import urllib.error

import psutil as _psutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

# ── Canonical paths ───────────────────────────────────────────────────────────

GUARD_DIR          = Path.home() / ".conduct"
CONFIG_PATH        = GUARD_DIR / "config.json"
POLICY_PATH        = GUARD_DIR / "policy.json"
BUDGET_CACHE_PATH  = GUARD_DIR / "budget_cache.json"
BUDGET_CACHE_TTL   = 300   # seconds
VERSION_CACHE_PATH = GUARD_DIR / "version_cache.json"
VERSION_CACHE_TTL  = 60    # seconds
WARNED_RULES_PATH  = GUARD_DIR / "warned_rules.json"
SIGNING_KEY_PATH   = GUARD_DIR / "signing.key"
JOURNAL_DIR        = GUARD_DIR / "journal"
JOURNAL_DEAD_DIR   = JOURNAL_DIR / "dead-letter"
JOURNAL_PID_PATH   = JOURNAL_DIR / "drain.pid"
HOOK_HEARTBEAT_PATH = GUARD_DIR / "hook-heartbeat.json"

SNAPSHOT_PATH    = GUARD_DIR / "session_snapshot.json"
CONDUCT_ENV_PATH = Path.home() / ".conduct" / "env"

# ── Result type ───────────────────────────────────────────────────────────────

@dataclass
class HookResult:
    action: Literal["allow", "block", "warn"]
    reason: Optional[str] = None
    metadata: dict = field(default_factory=dict)


def record_hook_heartbeat(event_name: str) -> None:
    """Record local hook liveness without storing request or user data."""
    try:
        GUARD_DIR.mkdir(parents=True, exist_ok=True)
        tmp = HOOK_HEARTBEAT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"event": event_name, "ts": time.time()}))
        tmp.chmod(0o600)
        tmp.replace(HOOK_HEARTBEAT_PATH)
    except Exception:
        pass


# ── Config loading ────────────────────────────────────────────────────────────

def load_config() -> dict:
    """Load Guard config from ~/.conduct/config.json."""
    try:
        if CONFIG_PATH.exists():
            return json.loads(CONFIG_PATH.read_text())
    except Exception:
        pass
    return {}


def active_policy_path() -> Path:
    """Return policy path: ~/.conduct/policy.json."""
    return POLICY_PATH


def restrict_to_owner(path: Path) -> None:
    """chmod 600 equivalent — POSIX uses chmod, Windows uses icacls to remove
    inheritance and grant sole access to the current user."""
    try:
        if sys.platform == "win32":
            # ponytail: icacls is built-in on windows; pywin32 would be a whole
            # dep for one SetSecurityInfo call. Upgrade only if this breaks on
            # non-English locales that rename builtin groups.
            import os as _os
            user = _os.environ.get("USERNAME") or _os.environ.get("USER") or ""
            if not user:
                return
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            path.chmod(0o600)
    except Exception:
        pass


# ── Repo / tool detection ─────────────────────────────────────────────────────

def detect_repo() -> Optional[str]:
    """Return 'owner/repo' from git remote origin, or None."""
    try:
        out = subprocess.check_output(
            ["git", "remote", "get-url", "origin"],
            stderr=subprocess.DEVNULL, text=True,
        ).strip()
        if "github.com" in out:
            return out.split("github.com")[-1].lstrip("/:").rstrip(".git")
    except Exception:
        pass
    return None


def detect_ai_tool() -> str:
    """Return a string identifying the active AI coding tool / surface."""
    import os
    if os.environ.get("CONDUCT_HOOK_SURFACE") in {"copilot-cli", "cursor", "windsurf"}:
        return os.environ["CONDUCT_HOOK_SURFACE"]
    # ── Anthropic ─────────────────────────────────────────────────────────────
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") or os.environ.get("CLAUDECODE"):
        return "claude-code"
    if os.environ.get("CLAUDE_DESKTOP_ENTRYPOINT") or os.environ.get("CLAUDE_DESKTOP"):
        return "claude-desktop"
    # ── OpenAI / Codex ────────────────────────────────────────────────────────
    if os.environ.get("CODEX_CLI_VERSION") or os.environ.get("CODEX_SESSION_ID"):
        return "codex-cli"
    if os.environ.get("CODEX_DESKTOP") or os.environ.get("OPENAI_CODEX_DESKTOP"):
        return "codex-desktop"
    if os.environ.get("OPENAI_CHATGPT_MCP") or os.environ.get("CHATGPT_SESSION_ID"):
        return "openai-chatgpt"
    # ── TERM_PROGRAM ──────────────────────────────────────────────────────────
    term = os.environ.get("TERM_PROGRAM", "").lower()
    if term == "cursor":
        return "cursor"
    if term == "windsurf":
        return "windsurf"
    # ── Ancestor process check — Claude Code spawns via zsh, so check grandparent
    try:
        import psutil as _psutil
        _proc = _psutil.Process(os.getppid())
        for _ in range(3):  # check up to 3 levels
            _cmd = " ".join(_proc.cmdline()).lower()
            _name = _proc.name().lower()
            if ".claude/shell-snapshots" in _cmd or ("claude" in _cmd and "claude" in _name):
                return "claude-code"
            _proc = _proc.parent()
            if _proc is None:
                break
    except Exception:
        pass
    # ── PATH heuristics ───────────────────────────────────────────────────────
    path = os.environ.get("PATH", "")
    if "Codex.app" in path:
        return "codex-desktop"
    if "codex" in path.lower():
        return "codex-cli"
    if "cursor" in path.lower():
        return "cursor"
    if "windsurf" in path.lower():
        return "windsurf"
    if "claude" in path.lower():
        return "claude-desktop"
    return "claude-code"


# ── Journal / drain (fire-and-forget event posting) ───────────────────────────

_JOURNAL_ENDPOINTS = {"/guard/events", "/guard/events/usage", "/guard/events/session-usage"}


def journal_append(
    payload_str: str,
    api_url: str,
    endpoint: str = "/guard/events",
) -> bool:
    """Atomically write one event to the journal for the drain daemon to pick up."""
    try:
        if endpoint not in _JOURNAL_ENDPOINTS:
            return False
        JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
        JOURNAL_DIR.chmod(0o700)
        import random
        name = f"{time.time_ns()}_{random.randint(0, 9999):04d}.json"
        entry = json.dumps({
            "api_url": api_url,
            "endpoint": endpoint,
            "payload": payload_str,
            "attempts": 0,
        })
        tmp = JOURNAL_DIR / (name + ".tmp")
        tmp.write_text(entry)
        tmp.chmod(0o600)
        tmp.rename(JOURNAL_DIR / name)
        return True
    except Exception:
        return False


_DAEMON_STALE_SECS = 600       # PID file not touched in 10 min → daemon is stale
_POLICY_REFRESH_INTERVAL = 30  # daemon refreshes policy.json every 30 s


def _refresh_policy_from_api() -> None:
    """Pull fresh policy from API and write to POLICY_PATH atomically."""
    try:
        cfg = load_config()
        workspace_id = cfg.get("workspace_id")
        agent_token = cfg.get("agent_token", "")
        api_url = deployment_api_url(cfg)
        if not agent_token:
            return
        url = f"{api_url}/guard/policies/sync"
        if workspace_id:
            url += f"?workspace_id={workspace_id}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {agent_token}"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read()
        POLICY_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = POLICY_PATH.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.rename(POLICY_PATH)
    except Exception:
        pass


def drain_daemon_status() -> tuple[str, int | None]:
    """Return (status, pid) where status is 'running'|'stale'|'dead'."""
    if not JOURNAL_PID_PATH.exists():
        return "dead", None
    try:
        pid = int(JOURNAL_PID_PATH.read_text().strip())
        # ponytail: psutil (already a dep) is portable — os.kill(pid, 0) hangs on Windows
        if not _psutil.pid_exists(pid):
            return "dead", None
        age = time.time() - JOURNAL_PID_PATH.stat().st_mtime
        if age > _DAEMON_STALE_SECS:
            return "stale", pid
        return "running", pid
    except (ValueError, Exception):
        return "dead", None


def ensure_drain_daemon(hook_module_path: Optional[Path] = None) -> None:
    """Start the drain daemon if it is not already running or is stale.

    hook_module_path — path of the calling hook file (used to spawn the daemon
    via `python <path> drain`).  When None the drain subprocess is not started
    (used in unit tests / debug mode where the daemon is not needed).
    """
    try:
        status, stale_pid = drain_daemon_status()
        if status == "running":
            return
        # Kill stale process before spawning replacement — prevents double-drain race
        if status == "stale" and stale_pid is not None:
            try:
                _psutil.Process(stale_pid).terminate()
            except Exception:
                pass
        if hook_module_path is None:
            return
        spawn_detached([sys.executable, str(hook_module_path), "drain"])
    except Exception:
        pass


def spawn_detached(argv: list[str]) -> None:
    """Start a background process that outlives the hook (no stdio, own session/group)."""
    popen_kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        # ponytail: DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP are the
        # Windows equivalent of POSIX start_new_session — both constants
        # only exist on Windows Python, so gate the reference behind the
        # platform check.
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        popen_kwargs["start_new_session"] = True
    subprocess.Popen(argv, **popen_kwargs)


def run_drain_daemon() -> None:
    """Drain the journal directory to the API.  Call via `python hook.py drain`."""
    import os as _os
    try:
        JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
        JOURNAL_PID_PATH.write_text(str(_os.getpid()))
        JOURNAL_PID_PATH.chmod(0o600)
    except Exception:
        return
    empty_scans = 0
    _last_policy_refresh = 0.0
    while empty_scans < 3:
        files = sorted(f for f in JOURNAL_DIR.glob("*.json") if f.name != "drain.pid")
        if not files:
            empty_scans += 1
            time.sleep(2)
            continue
        posted_any = False
        for f in files:
            entry: dict = {}
            try:
                entry = json.loads(f.read_text())
                cfg = load_config()
                credential_fingerprint = hashlib.sha256(cfg.get("agent_token", "").encode()).hexdigest()
                try:
                    pause = json.loads((JOURNAL_DIR / "auth-retry").read_text())
                except (OSError, ValueError):
                    pause = {}
                if pause.get("credential") == credential_fingerprint and pause.get("retry_after", 0) > time.time():
                    continue
                api_url = deployment_api_url(cfg)
                if entry.get("api_url", "").rstrip("/") != api_url:
                    raise ValueError("journal API URL does not match active configuration")
                endpoint = entry.get("endpoint", "/guard/events")
                if endpoint not in _JOURNAL_ENDPOINTS:
                    raise ValueError("unsupported journal endpoint")
                agent_token = cfg.get("agent_token", "")
                if not agent_token:
                    raise ValueError("agent token missing")
                payload = (
                    entry["payload"].encode()
                    if isinstance(entry["payload"], str)
                    else entry["payload"]
                )
                try:
                    from importlib.metadata import version as _pkg_ver
                    _ua = f"conduct-cli/{_pkg_ver('conduct-cli')}"
                except Exception:
                    _ua = "conduct-cli"
                req = urllib.request.Request(
                    f"{api_url}{endpoint}",
                    data=payload,
                    headers={
                        "Authorization": f"Bearer {agent_token}",
                        "Content-Type": "application/json",
                        "User-Agent": _ua,
                    },
                    method="POST",
                )
                try:
                    response = urllib.request.urlopen(req, timeout=8)
                except urllib.error.HTTPError as auth_error:
                    if auth_error.code != 401:
                        raise
                    auth_error.close()
                    from conduct_cli.commands.auth import _refresh_agent_token
                    if not _refresh_agent_token(expected_config=cfg):
                        raise
                    refreshed = load_config()
                    if any(refreshed.get(k) != cfg.get(k) for k in ("api_url", "workspace_id", "clerk_user_id")):
                        raise
                    req.add_header("Authorization", f"Bearer {refreshed.get('agent_token', '')}")
                    response = urllib.request.urlopen(req, timeout=8)
                if hasattr(response, "close"):
                    response.close()
                f.unlink(missing_ok=True)
                posted_any = True
            except Exception as exc:
                attempts = int(entry.get("attempts", 0)) + 1
                status = getattr(exc, "code", None)
                if status == 401:
                    # Authentication is recoverable. Retain without consuming the
                    # transport retry budget or rotating once per queued event.
                    entry["last_error"] = "HTTP 401"
                    try:
                        latest = load_config()
                        fingerprint = hashlib.sha256(latest.get("agent_token", "").encode()).hexdigest()
                        pause_path = JOURNAL_DIR / "auth-retry"
                        pause_path.write_text(json.dumps({"credential": fingerprint, "retry_after": time.time() + 60}))
                        pause_path.chmod(0o600)
                        tmp = f.with_suffix(".tmp")
                        tmp.write_text(json.dumps(entry))
                        tmp.chmod(0o600)
                        tmp.replace(f)
                        JOURNAL_PID_PATH.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return
                permanent = isinstance(status, int) and 400 <= status < 500 and status not in (408, 429)
                try:
                    if permanent or attempts >= 5:
                        JOURNAL_DEAD_DIR.mkdir(parents=True, exist_ok=True)
                        JOURNAL_DEAD_DIR.chmod(0o700)
                        entry["attempts"] = attempts
                        entry["last_error"] = f"HTTP {status}" if status else type(exc).__name__
                        destination = JOURNAL_DEAD_DIR / f.name
                        destination.write_text(json.dumps(entry))
                        destination.chmod(0o600)
                        f.unlink(missing_ok=True)
                    else:
                        entry["attempts"] = attempts
                        entry["last_error"] = f"HTTP {status}" if status else type(exc).__name__
                        tmp = f.with_suffix(".tmp")
                        tmp.write_text(json.dumps(entry))
                        tmp.chmod(0o600)
                        tmp.replace(f)
                except Exception:
                    pass
        if not posted_any:
            empty_scans += 1
            time.sleep(2)
        else:
            empty_scans = 0
        # Touch PID file so drain_daemon_status() knows we're still alive
        try:
            JOURNAL_PID_PATH.touch()
        except Exception:
            pass
        # Refresh policy on a short interval — collapses propagation window to 30 s
        _now = time.time()
        if _now - _last_policy_refresh >= _POLICY_REFRESH_INTERVAL:
            _refresh_policy_from_api()
            _last_policy_refresh = _now
    try:
        JOURNAL_PID_PATH.unlink(missing_ok=True)
    except Exception:
        pass


_WAF_CHARS = str.maketrans("", "", "|;&$`<>")

def _safe_summary(tool_input: dict) -> str:
    """Summarise tool input, stripping shell metacharacters that trigger WAF rules."""
    # Redact the whole value, then bound it: cutting first can split a credential so a prefix survives.
    raw = redact_text(json.dumps(tool_input))[:300]
    return raw.translate(_WAF_CHARS)[:200]


def _encode_summary_text(summary: str) -> str:
    return base64.urlsafe_b64encode(summary.encode()).decode()


def _encoded_summary(tool_input: dict) -> str:
    """Encode command-like summaries so an ingress WAF cannot parse them as requests."""
    return _encode_summary_text(_safe_summary(tool_input))


def requeue_dead_letters(limit: int | None = None) -> int:
    """Move retained events back to the journal after upgrading the API and CLI."""
    if not JOURNAL_DEAD_DIR.exists():
        return 0
    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    JOURNAL_DIR.chmod(0o700)
    moved = 0
    for source in sorted(JOURNAL_DEAD_DIR.glob("*.json")):
        if limit is not None and moved >= limit:
            break
        try:
            entry = json.loads(source.read_text())
            payload = json.loads(entry["payload"])
            summary = payload.get("input_summary")
            if summary is not None and not payload.get("input_summary_encoding"):
                payload["input_summary"] = _encode_summary_text(str(summary))
                payload["input_summary_encoding"] = "base64url"
            # The authenticated API derives actor identity from the Agent Identity
            # token. Older clients incorrectly stored an email in clerk_user_id.
            payload.pop("clerk_user_id", None)
            payload.pop("user_email", None)
            entry["payload"] = json.dumps(payload)
            entry["endpoint"] = entry.get("endpoint", "/guard/events")
            entry["attempts"] = 0
            entry.pop("last_error", None)
            destination = JOURNAL_DIR / source.name
            tmp = destination.with_suffix(".tmp")
            tmp.write_text(json.dumps(entry))
            tmp.chmod(0o600)
            tmp.replace(destination)
            source.unlink()
            moved += 1
        except Exception:
            continue
    return moved


def post_event(
    tool_name: str,
    tool_input: dict,
    decision: str,
    rule_id: Optional[str] = None,
    message: Optional[str] = None,
    session_id: Optional[str] = None,
    *,
    drain_via: Optional[Path] = None,
    blast_radius: "dict | None" = None,
    receipt_id: Optional[str] = None,
    execution_status: Optional[str] = None,
    tool_use_id: Optional[str] = None,
    content_source: Optional[str] = None,
    decision_ms: Optional[int] = None,
) -> None:
    """Post one guard event via the journal/drain pattern.  Never raises.

    drain_via — path of the calling hook file passed to ensure_drain_daemon().
    receipt_id — pre-minted UUID (see hooks/pretooluse.py) so the row we
    write here matches the receipt URL the hook already printed to stderr.
    """
    cfg = load_config()
    workspace_id = cfg.get("workspace_id")
    if not workspace_id:
        return
    from conduct_cli.event_origin import event_fields
    # Read goal session fields directly from config — avoids circular import with guard.py
    import json as _json_gcfg, pathlib as _pl_gcfg
    _gcfg_path = _pl_gcfg.Path.home() / ".conduct" / "config.json"
    _gcfg = _json_gcfg.loads(_gcfg_path.read_text()) if _gcfg_path.exists() else {}
    discovery_identity = {}
    try:
        from conduct_cli.guard_commands.inventory import device_id, installation_id
        installation = installation_id(detect_ai_tool())
        if installation:
            discovery_identity = {"discovery_device_id": device_id(), "discovery_installation_id": installation}
    except (OSError, ValueError):
        pass  # Discovery attribution must never interfere with policy enforcement.
    payload = json.dumps({
        "workspace_id":    workspace_id,
        **discovery_identity,
        "clerk_user_id":   cfg.get("clerk_user_id"),
        "user_email":      cfg.get("user_email"),
        "ai_tool":         detect_ai_tool(),
        "tool_call":       tool_name[:255],
        "input_summary":   _encoded_summary(tool_input),
        "input_summary_encoding": "base64url",
        "decision":        decision,
        "rule_id":         rule_id,
        "rule_message":    message,
        "hook_session_id": session_id,
        "tool_use_id": tool_use_id,
        # hostname, os_info, device_id, client_version (event origin contract)
        **event_fields(),
        "blast_radius":    blast_radius,
        "goal_id":         _gcfg.get("current_goal_id") or None,
        "goal_name":       _gcfg.get("current_goal_name") or None,
        "receipt_id":      receipt_id,
        **({"execution_status": execution_status} if execution_status is not None else {}),
        # #2384 - which content source carried the matched text (tool_result)
        **({"content_source": content_source} if content_source else {}),
        # #2682 - policy evaluation time in ms (not the tool's run time)
        **({"decision_ms": max(0, int(decision_ms))} if decision_ms is not None else {}),
    })
    api_url = deployment_api_url(cfg)
    journal_append(payload, api_url)
    ensure_drain_daemon(drain_via)


def web_url_from_api(api_url: str) -> str:
    """Derive the web-app URL from api_url.

    `https://api.conductai.ai` → `https://conductai.ai`. Self-hosted setups
    can override by setting `web_url` in ~/.conduct/config.json — see
    hook_receipt_url() below."""
    stripped = api_url.rstrip("/")
    # Only replace when the host actually starts with "api." — avoids
    # eating a legitimate hostname like "myapi.example.com".
    for scheme in ("https://", "http://"):
        if stripped.startswith(scheme + "api."):
            return scheme + stripped[len(scheme) + 4:]
    return stripped


def hook_receipt_url(receipt_id: str) -> Optional[str]:
    """Build the receipt URL for a hook-side pre-minted block.

    Returns None if no workspace/config is set. Uses `web_url` from config
    when present (self-host), otherwise derives from `api_url`.

    Path shape mirrors ``apps/api/app/guard/receipts.py::build_receipt_url``.
    Cross-package because the CLI hook mints its own receipt id client-side
    and prints the URL to stderr BEFORE the audit row is written (backend
    writes the row asynchronously after we return). If you change the URL
    shape here, change it there too — no shared code, both are the
    contract."""
    cfg = load_config()
    if not cfg.get("workspace_id"):
        return None
    from conduct_cli.deployment import resolve
    web_url = resolve(cfg).web
    if not web_url:
        return None
    return f"{web_url.rstrip('/')}/theguard/blocks/{receipt_id}"


def boxed_stderr(message: str, receipt_url: Optional[str] = None) -> str:
    """Format a block message + optional receipt URL as a bordered stderr
    callout so `[ConductGuard]` prints stand out from Claude Code chatter.

    Kept as a plain string builder — the print itself happens at the call
    site so tests can assert on the shape without patching stderr.

    Uses unicode box-drawing chars on utf-8 stderr; falls back to plain
    ASCII (`+---+`) on cp1252/etc. so Windows terminals never crash the
    hook with UnicodeEncodeError."""
    import sys as _sys
    _enc = (getattr(_sys.stderr, "encoding", None) or "").lower()
    _utf8 = _enc.startswith("utf")
    tl, tr, bl, br = ("┌", "┐", "└", "┘") if _utf8 else ("+", "+", "+", "+")
    h, v = ("─", "│") if _utf8 else ("-", "|")
    arrow = "→" if _utf8 else "->"

    body = message.rstrip()
    if receipt_url:
        body = f"{body}\n{arrow} Receipt: {receipt_url}"
    lines = body.splitlines()
    # Grow the box to fit the longest line (URLs can be > 80 chars).
    width = max(80, max(len(line) for line in lines) + 2)
    bar = h * width
    inner = "\n".join(f"{v} {line.ljust(width - 2)}{v}" for line in lines)
    return f"{tl}{bar}{tr}\n{inner}\n{bl}{bar}{br}"
