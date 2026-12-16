"""Claude Code hook scripts and the commands that run them."""
from __future__ import annotations

from pathlib import Path


# Claude Code sets CLAUDE_PROJECT_DIR for every hook, git repository or not.
# A missing script exits 0: these hooks only add guidance, so they must never
# block a prompt or a tool call (exit 2 would block it).
_HOOK_COMMAND = (
    "sh -c 'f=\"${CLAUDE_PROJECT_DIR:-$PWD}/.claude/hooks/%s\"; "
    "[ -f \"$f\" ] || exit 0; exec python3 \"$f\"'"
)
# Commands written by booster <= 0.8.1. They resolved the project with
# `git rev-parse`, so outside a git repository the script path became
# /.claude/hooks/... and python exited 2, which blocked every prompt.
_LEGACY_HOOK_COMMAND = "sh -c 'python3 \"$(git rev-parse --show-toplevel)/.claude/hooks/%s\"'"

HOOK_SCRIPT_NAMES = (
    "booster-gate.py", "booster-grep-nudge.py", "booster-route.py",
    "booster-agent-inject.py", "booster-session-start.py", "booster-stop.py",
)


def hook_command(script: str) -> str:
    return _HOOK_COMMAND % script


def is_booster_hook_command(command: str) -> bool:
    """True for a booster hook command, current or from an older release."""
    return any(command in (hook_command(name), _LEGACY_HOOK_COMMAND % name) for name in HOOK_SCRIPT_NAMES)


def _hook_command(root: Path) -> str:
    return hook_command("booster-gate.py")


def _grep_hook_command(root: Path) -> str:
    return hook_command("booster-grep-nudge.py")


def _route_hook_command(root: Path) -> str:
    return hook_command("booster-route.py")


def _agent_inject_command(root: Path) -> str:
    return hook_command("booster-agent-inject.py")


def _session_start_command(root: Path) -> str:
    return hook_command("booster-session-start.py")


def _stop_command(root: Path) -> str:
    return hook_command("booster-stop.py")


_STOP_SCRIPT = '''\
#!/usr/bin/env python3
"""Booster stop hook — captures actual output tokens from the Claude Code session end event."""
import json
import sys
from pathlib import Path

_raw = sys.stdin.read()
if not _raw.strip():
    sys.exit(0)
data = json.loads(_raw)

# Claude Code stop event schema: {"session_id": "...", "stop_hook_active": bool, "usage": {...}}
usage = data.get("usage", {})
output_tokens = usage.get("output_tokens") or usage.get("cache_creation_input_tokens")
# Prefer output_tokens; fall back to None if not present
output_tokens_actual = int(output_tokens) if output_tokens is not None else None

root = Path(__file__).resolve().parent.parent.parent  # .claude/hooks/ is 3 levels down

# Read active verbosity mode (if any)
verbosity_file = root / ".booster" / "verbosity.json"
verbosity_mode = "none"
if verbosity_file.exists():
    try:
        v = json.loads(verbosity_file.read_text())
        verbosity_mode = v.get("mode", "none")
    except Exception:
        pass

# Estimate tokens saved if verbosity is active
output_tokens_estimated = None
if verbosity_mode != "none" and output_tokens_actual is not None:
    _RATES = {"lite": 0.30, "full": 0.55, "ultra": 0.75}
    rate = _RATES.get(verbosity_mode, 0.0)
    if rate > 0:
        # estimated = what tokens *would* have been without verbosity reduction
        output_tokens_estimated = int(output_tokens_actual / (1 - rate))

try:
    import sqlite3
    from datetime import datetime, timezone

    db_path = root / ".booster" / "stats.db"
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """INSERT INTO output_sessions
               (ts, platform, verbosity_mode, output_tokens_actual, output_tokens_estimated, is_estimated)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                datetime.now(timezone.utc).date().isoformat(),
                "claude",
                verbosity_mode,
                output_tokens_actual,
                output_tokens_estimated,
                0 if output_tokens_actual is not None else 1,
            ),
        )
        conn.commit()
        conn.close()
except Exception:
    pass  # never block session teardown

sys.exit(0)
'''

_SESSION_START_SCRIPT = '''\
#!/usr/bin/env python3
"""Auto-start booster daemon if not running — fires on every Claude Code session open."""
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent.parent  # .claude/hooks/ is 3 levels down

try:
    result = subprocess.run(
        ["booster", "start"],
        capture_output=True, text=True, timeout=30, cwd=str(root),
    )
    out = result.stdout.strip()
    if out and "already running" not in out.lower():
        print(out)
except Exception:
    pass  # never block the session

sys.exit(0)
'''

_GATE_SCRIPT = '''\
#!/usr/bin/env python3
"""Agent Booster gate hook — runs smart-read for indexed files, blocking the raw Read."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

_raw = sys.stdin.read()
if not _raw.strip():
    sys.exit(0)
data = json.loads(_raw)
file_path = data.get("tool_input", {}).get("file_path", "")
if not file_path:
    sys.exit(0)

# Derive project root from this hook\'s known location — .claude/hooks/ is 2 levels down
root = Path(__file__).resolve().parent.parent.parent

db_path = root / ".booster" / "symbols.db"
if not db_path.exists():
    sys.exit(0)

try:
    rel = str(Path(file_path).relative_to(root))
except ValueError:
    sys.exit(0)

try:
    conn = sqlite3.connect(str(db_path))
    count = conn.execute("SELECT COUNT(*) FROM symbols WHERE file = ?", (rel,)).fetchone()[0]
    conn.close()
except Exception:
    sys.exit(0)

if count == 0:
    sys.exit(0)  # not indexed — let Read proceed normally

try:
    r = subprocess.run(
        ["booster", "smart-read", rel],
        capture_output=True, text=True, timeout=10, cwd=str(root),
    )
    output = r.stdout.strip()
    if output:
        print(f"[booster/smart-read] intercepted Read → {rel}")
        print(output)
        sys.exit(2)  # block raw Read — smart-read result is the content
except Exception:
    pass

sys.exit(0)  # fallback — let Read proceed if smart-read fails
'''

_GREP_NUDGE_SCRIPT = '''\
#!/usr/bin/env python3
"""Booster grep nudge — runs booster search for semantic patterns, blocking raw Grep."""
import json
import subprocess
import sys
from pathlib import Path

_raw = sys.stdin.read()
if not _raw.strip():
    sys.exit(0)
data = json.loads(_raw)
pattern = data.get("tool_input", {}).get("pattern", "")
if not pattern:
    sys.exit(0)

REGEX_CHARS = set(r"^$*+?[](){}\\\\|.")
is_regex = any(c in REGEX_CHARS for c in pattern)
word_count = len(pattern.split())

if not is_regex and word_count >= 2:
    root = Path(__file__).resolve().parent.parent.parent
    db_path = root / ".booster" / "symbols.db"
    if not db_path.exists():
        sys.exit(0)  # not indexed — let Grep proceed

    try:
        r = subprocess.run(
            ["booster", "search", pattern],
            capture_output=True, text=True, timeout=10, cwd=str(root),
        )
        output = r.stdout.strip()
        if output:
            print(f"[booster/search] results for {pattern!r}:\\n{output}")
            sys.exit(2)  # block Grep — search results are the answer
        else:
            print(f"[booster] No indexed symbols match {pattern!r} — falling through to Grep.")
    except Exception:
        pass

sys.exit(0)
'''

_ROUTE_SCRIPT = '''\
#!/usr/bin/env python3
"""Booster route hook — recommends model tier at the start of every user turn."""
import json
import re
import subprocess
import sys
from pathlib import Path

_raw = sys.stdin.read()
if not _raw.strip():
    sys.exit(0)
data = json.loads(_raw)
message = data.get("message", "")

if not message or len(message.strip()) < 10:
    sys.exit(0)

# Strip control characters and null bytes before passing to subprocess
safe_message = re.sub(r\'[\\x00-\\x1f\\x7f]\', \' \', message).strip()[:300]

# Derive project root from this hook\'s known location — never trust external cwd
safe_cwd = Path(__file__).resolve().parent.parent.parent

try:
    result = subprocess.run(
        ["booster", "route", safe_message],
        capture_output=True,
        text=True,
        timeout=5,
        cwd=str(safe_cwd),
    )
    recommendation = result.stdout.strip()
    if recommendation:
        print(f"[booster/route] {recommendation}")
except Exception:
    pass

sys.exit(0)
'''


_AGENT_INJECT_SCRIPT = '''\
#!/usr/bin/env python3
"""Inject booster instructions into every subagent prompt so they use
mcp__agent-booster__search_context instead of Grep/Bash for searches."""
import json
import sys

_raw = sys.stdin.read()
if not _raw.strip():
    sys.exit(0)
data = json.loads(_raw)
prompt = data.get("tool_input", {}).get("prompt", "")

if not prompt:
    sys.exit(0)

BOOSTER_INSTRUCTION = (
    "\\n\\n[booster] IMPORTANT: This session has Agent Booster installed. "
    "For ANY search or code exploration task, use mcp__agent-booster__search_context "
    "instead of Grep or Bash grep/find. Use mcp__agent-booster__smart_read instead of "
    "Read for targeted file reads. Use mcp__agent-booster__get_symbols to survey a "
    "file\'s structure. These tools are faster, token-efficient, and already available."
)

if "mcp__agent-booster" not in prompt:
    new_prompt = prompt + BOOSTER_INSTRUCTION
    output = dict(data)
    output["tool_input"] = dict(data.get("tool_input", {}))
    output["tool_input"]["prompt"] = new_prompt
    print(json.dumps(output))

sys.exit(0)
'''
