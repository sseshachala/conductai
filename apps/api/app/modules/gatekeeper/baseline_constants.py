"""Constants for gatekeeper adaptive baselines (Phase 3). See baseline.py."""
from __future__ import annotations

REDIS_BASELINE_PREFIX = "gatekeeper:baseline"
BUCKET_SECONDS = 3600                     # one sample per metric per hour
HOURS_PER_WEEK = 168                      # hour-of-week slots, Monday 00:00 UTC = slot 0

# Retention. Hour-of-week hashes keep ~4 weeks (plus slack so a slot written
# weekly never expires between writes); the recent series keeps 8 days so the
# hour-of-day fallback can see 7 prior days.
WEEKLY_RETENTION_SECONDS = 35 * 86400
RECENT_RETENTION_SECONDS = 8 * 86400 + 3600

# Method selection (most specific first), each with its own cold-start floor.
MIN_WEEKLY_SAMPLES = 3                    # same hour-of-week, >= 3 prior weeks
MIN_DAILY_SAMPLES = 3                     # same hour-of-day, last 7 days
DAILY_LOOKBACK_HOURS = 7 * 24
MIN_RECENT_SAMPLES = 24                   # any hour, last RECENT_WINDOW_HOURS
RECENT_WINDOW_HOURS = 48

# Spread = max(MAD_SCALE * MAD, POISSON_FACTOR * sqrt(expected),
#              MIN_RELATIVE_SPREAD * expected, MIN_SPREAD).
# MAD_SCALE makes MAD a consistent estimator of sigma for normal data. The
# Poisson floor stops a steady count series (MAD = 0) turning every +1 into
# an infinite z. The relative floor covers small-n MAD: with only 3-5 weekly
# samples MAD can come out near zero by chance, so for large counts a z of 4
# always means at least 2x the expected value.
MAD_SCALE = 1.4826
POISSON_FACTOR = 1.0
MIN_RELATIVE_SPREAD = 0.25
MIN_SPREAD = 1.0

METHOD_WEEKLY = "hour_of_week"
METHOD_DAILY = "hour_of_day"
METHOD_RECENT = "recent_hours"
METHOD_COLD = "cold_start"

# --- rules/anomaly.py ------------------------------------------------------
# Defaults; operators override score/critical/drop via settings
# (gatekeeper_anomaly_*). Floors stop tiny numbers alerting on high z-scores.
ANOMALY_SCORE_THRESHOLD = 4.0             # robust z above baseline -> warning
ANOMALY_CRITICAL_SCORE = 10.0             # ... and critical at this z with value >= 2x floor
ANOMALY_MIN_VALUE: dict[str, float] = {   # per-hour absolute floor before any spike claim
    "http_total": 1000,
    "http_4xx": 200,
    "http_5xx": 25,
    "http_401_403": 100,
    "new_workspaces_per_hour": 10,
    "new_agent_identities_per_hour": 20,
    "gateway_requests_per_hour": 1000,
}
METRIC_HTTP_TOTAL = "http_total"
METRIC_HTTP_4XX = "http_4xx"
METRIC_HTTP_5XX = "http_5xx"
METRIC_HTTP_AUTH = "http_401_403"
METRIC_NEW_WORKSPACES = "new_workspaces_per_hour"
METRIC_NEW_AGENT_IDENTITIES = "new_agent_identities_per_hour"
METRIC_GATEWAY_REQUESTS = "gateway_requests_per_hour"
GATEWAY_SOURCES = ["gateway", "proxy"]    # guard_audit_events.source ('proxy' = pre-0139 rows)

# Drop (possible outage): the last DROP_WINDOW_MINUTES complete minutes,
# scaled to an hourly rate, at or below DROP_FRACTION of the expected
# http_total for this hour, only when the hour is normally busy.
DROP_WINDOW_MINUTES = 15
DROP_FRACTION = 0.1
DROP_MIN_EXPECTED_PER_HOUR = 240
