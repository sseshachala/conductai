"""Constants for request-origin capture (session, host, OS, client, IP) on audit rows."""
import re

# Header names (lower-case). The x-conductai-* set is the CLI contract.
HDR_DEVICE_ID = "x-conductai-device-id"
HDR_HOSTNAME = "x-conductai-hostname"
HDR_OS = "x-conductai-os"
# Precedence: explicit Conduct header, legacy Conduct header, then Claude Code's own.
SESSION_HEADERS = ("x-conductai-session-id", "x-conduct-session-id", "x-claude-code-session-id")
HDR_USER_AGENT = "user-agent"

# Length caps (match or sit under the column widths in models/audit.py).
MAX_SESSION_ID = 128
MAX_HOSTNAME = 255
MAX_OS = 128
MAX_DEVICE_ID = 64
MAX_CLIENT_VERSION = 64
MAX_CLIENT_IP = 64
MAX_USER_AGENT = 512

# C0/C1 control characters, DEL and Unicode line/paragraph separators.
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")

UNKNOWN_TOOL = "unknown"
# (compiled pattern over the User-Agent, ai_tool). First match wins; group "v" = version.
# Order matters: specific CLIs before generic SDK markers.
_VER = r"(?:[/ ](?P<v>[0-9][0-9A-Za-z.+_-]*))?"
UA_PATTERNS = (
    (re.compile(r"claude[-_]?(?:cli|code)" + _VER, re.I), "claude-code"),
    (re.compile(r"codex(?:[-_ ]?(?:cli_rs|cli|tui|desktop|exec))?" + _VER, re.I), "codex"),
    (re.compile(r"(?:github[-_ ]?)?copilot(?:[-_ ]?(?:chat|cli|agent))?" + _VER, re.I), "copilot"),
    (re.compile(r"cursor" + _VER, re.I), "cursor"),
    (re.compile(r"anthropic(?:/[A-Za-z]+)?" + _VER, re.I), "anthropic-sdk"),
    (re.compile(r"openai(?:/[A-Za-z]+)?" + _VER, re.I), "openai-sdk"),
)

# Cloudflare's connecting-IP header; honoured only from a trusted peer.
HDR_CF_CONNECTING_IP = "cf-connecting-ip"
