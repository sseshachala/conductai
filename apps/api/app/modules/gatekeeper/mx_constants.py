"""Constants for the signup mail-server (MX) check."""
from __future__ import annotations

MX_CACHE_PREFIX = "gatekeeper:mx"
MX_CACHE_SECONDS = 24 * 3600
MX_TIMEOUT_SECONDS = 2.0          # per lookup, whole resolution
MX_MAX_LOOKUPS_PER_RUN = 20       # bound DNS work per 5-minute pass
# Cached verdicts.
HAS_MAIL = "mail"                 # MX record, or an A/AAAA record (implicit MX, RFC 5321 §5.1)
NO_MAIL = "none"                  # domain exists with neither, or does not exist
NO_MAIL_CRITICAL = 3              # signups from mail-less domains in the window
