"""Constants for the anonymous-trial Cloudflare Turnstile human check."""
from __future__ import annotations

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
SITEVERIFY_TIMEOUT_SECONDS = 5.0
# Turnstile tokens are at most 2048 characters; anything longer is junk.
MAX_TOKEN_LENGTH = 2048
# Accepted in addition to TURNSTILE_ALLOWED_HOSTNAMES in local environments.
LOCAL_HOSTNAMES = ("localhost", "127.0.0.1")

# Response details. Kept generic so a caller learns nothing about whether a
# challenge exists beyond what the existing 410 already says.
DETAIL_VERIFICATION_REQUIRED = "human_verification_required"
DETAIL_VERIFICATION_FAILED = "human_verification_failed"
DETAIL_VERIFICATION_UNAVAILABLE = "human_verification_unavailable"

LOG_EVENT_SECRET_MISSING = "guard.trial.turnstile_secret_missing"
LOG_EVENT_SITEVERIFY_ERROR = "guard.trial.turnstile_siteverify_error"
LOG_EVENT_SITEVERIFY_REJECTED = "guard.trial.turnstile_rejected"
LOG_EVENT_VERIFIED = "guard.trial.human_verified"
LOG_EVENT_REDEEM_UNVERIFIED = "guard.trial.redeem_unverified"
