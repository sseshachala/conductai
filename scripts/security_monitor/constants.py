"""Constants for the outside-in security monitor (stdlib only, no secrets)."""
from __future__ import annotations

# --- Targets (overridable via env, see run.py) ---------------------------
DEFAULT_API_BASE = "https://api.conductai.ai"
DEFAULT_WEB_BASE = "https://conductai.ai"
DEFAULT_GATEWAY_BASE = "https://gateway.conductai.ai"

# Every live public host. HSTS is checked on each URL; TLS expiry on each host
# (plus the API/web/gateway bases). API and gateway use /health, which the
# probe-burst limiter exempts. clerk.* is Clerk-hosted (cert only);
# staging.* sits behind Vercel SSO (401), so cert only. flight/docs/schemas.conductai.ai do not
# resolve today: add them here when they go live.
HSTS_URLS: tuple[str, ...] = (
    "https://conductai.ai/",
    "https://www.conductai.ai/",
    "https://app.conductai.ai/",
    "https://api.conductai.ai/health",
    "https://gateway.conductai.ai/health",
)
EXTRA_TLS_HOSTS: tuple[str, ...] = (
    "www.conductai.ai", "app.conductai.ai", "staging.conductai.ai", "clerk.conductai.ai",
)

ENV_API_BASE = "SECMON_API_BASE"
ENV_WEB_BASE = "SECMON_WEB_BASE"
ENV_GATEWAY_BASE = "SECMON_GATEWAY_BASE"
ENV_STATE_FILE = "SECMON_STATE_FILE"
ENV_SLACK_WEBHOOK = "SECURITY_SLACK_WEBHOOK_URL"
ENV_GITHUB_TOKEN = "GITHUB_TOKEN"
ENV_FINDINGS_TOKEN = "SECURITY_MONITOR_GITHUB_TOKEN"  # optional, wider-scope read token
ENV_GITHUB_REPOSITORY = "GITHUB_REPOSITORY"
ENV_GITHUB_API_URL = "GITHUB_API_URL"
ENV_STEP_SUMMARY = "GITHUB_STEP_SUMMARY"
ENV_RUN_URL = "SECMON_RUN_URL"

DEFAULT_STATE_FILE = ".security-monitor/state.json"
STATE_VERSION = 1

# --- HTTP -------------------------------------------------------------------
HTTP_TIMEOUT_SECONDS = 15.0
TLS_TIMEOUT_SECONDS = 10.0
USER_AGENT = "conduct-security-monitor/1"
MAX_BODY_READ_BYTES = 2048  # bodies are read only to drain; never logged

# --- Probe expectations -------------------------------------------------------
# The API probe-burst limiter counts 401/403/404/405/410/422 per client IP and
# trips at 60 in 300 s. Keep this run's counted requests far below that.
LIMITER_COUNTED_STATUSES = frozenset({401, 403, 404, 405, 410, 422})
MAX_COUNTED_4XX_PER_RUN = 10

TLS_MIN_DAYS_REMAINING = 14
HSTS_HEADER = "strict-transport-security"

SUBMIT_PAYLOAD = {"yaml_content": "name: x", "recaptcha_token": "fake"}
WEBHOOK_PAYLOAD: dict = {}

# --- GitHub findings ----------------------------------------------------------
DEFAULT_GITHUB_API_URL = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
GITHUB_PER_PAGE = 100
GITHUB_MAX_PAGES = 10
DEPENDABOT_SEVERITIES = ("critical", "high")
CODE_SCANNING_SEVERITIES = frozenset({"critical", "high", "error"})

# --- Alerting -----------------------------------------------------------------
SLACK_TIMEOUT_SECONDS = 10.0
SLACK_MAX_LINES = 25
MESSAGE_MAX_CHARS = 3500
REDACTED = "[redacted]"

# --- Result statuses ----------------------------------------------------------
PASS = "pass"
FAIL = "fail"
UNAVAILABLE = "unavailable"
