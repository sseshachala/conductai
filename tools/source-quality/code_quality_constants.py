"""Policy for the logging-redaction and env-config checks; maintainer review required."""

import re

EVENT_COMPLETED = "code_quality_check_completed"
EVENT_FAILED = "code_quality_check_failed"

RULE_LOG_REDACTION = "log-redaction"
RULE_ENV_READ = "env-read"
SUPPRESSION_MARKERS = {
    RULE_LOG_REDACTION: "noqa: log-redaction",
    RULE_ENV_READ: "noqa: env-read",
}

# Rule 1: scope of the logging-redaction check.
LOG_SCOPE_PREFIXES = ("apps/api/", "packages/conduct-cli/")
LOG_RECEIVERS = frozenset({"logger", "log", "_log", "_logger", "LOGGER", "LOG", "logging", "structlog"})
LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "bind", "log"})
SENSITIVE_RE = re.compile(
    r"(token(?!s\b)|secret|passw(or)?d|authorization|api[_-]?key|apikey|bearer|private[_-]?key|"
    r"credentials?(?!_(?:key|from|ref|name|id)\b))",
    re.IGNORECASE,
)
# Names that describe a sensitive value without carrying it.
SAFE_AFFIX_RE = re.compile(
    r"(_(count|len|length|ttl|id|ids|type|kind|present|hash|prefix|name|names|expires|expiry|from|ref|"
    r"status|source|age|ok|valid|configured|set|missing|usage|limit|budget|fingerprint)|"
    r"^(has|is|num|n|no)_)$|^(has|is|num|n|no)_",
    re.IGNORECASE,
)

# Rule 2: scope of the env-read check.
ENV_SCOPE_PREFIX = "apps/api/app/"
ENV_ALLOWED_NAMES = frozenset({"config.py", "settings.py", "constants.py"})
ENV_ALLOWED_NAME_MARKERS = ("_config.py", "_settings.py", "_constants.py", "config_", "constants_", "settings_")
ENV_ALLOWED_DIRECTORIES = frozenset({"config", "settings", "constants"})
ENV_GET_ATTRIBUTES = frozenset({"get", "pop", "setdefault"})

GITHUB_ACTIONS_ENV = "GITHUB_ACTIONS"
