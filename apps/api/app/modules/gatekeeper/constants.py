"""Constants for the gatekeeper detector framework."""
from __future__ import annotations

SEVERITIES = ("info", "warning", "critical")
ALERT_MIN_SEVERITY = "warning"      # info findings are logged, not alerted

REDIS_DEDUPE_PREFIX = "gatekeeper:dedupe"
REDIS_HTTP_PREFIX = "gatekeeper:http"  # per-minute HTTP counters (see app/middleware/request_metrics.py)
HTTP_COUNTER_TTL_SECONDS = 3 * 3600
# Hash fields inside gatekeeper:http:<epoch_minute>:
#   "total"                     every non-exempt request
#   "s:<status>"                per status code, status >= 400 only
#   "p:<METHOD> <template>:<status>"  per route template, status >= 400 only
HTTP_FIELD_TOTAL = "total"
HTTP_FIELD_STATUS = "s:"
HTTP_FIELD_PATH = "p:"
HTTP_EXEMPT_PATHS = frozenset({"/health", "/health/sandbox", "/health/stream", "/live", "/ready"})

ALERT_SURFACE = "gatekeeper"
SLACK_MAX_FINDINGS_PER_RUN = 10
DETAIL_MAX_CHARS = 600
RULE_ERROR_EVENT = "gatekeeper.rule_error"
FINDING_EVENT = "gatekeeper.finding"
RUN_EVENT = "gatekeeper.run"
REDIS_WARN_INTERVAL_SECONDS = 60.0
ALERT_FAILED_EVENT = "gatekeeper.alert_failed"
