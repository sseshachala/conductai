"""Constants for the new-signup notification email."""
from __future__ import annotations

# Key in ``Session.info`` where onboarding queues signups until the caller commits.
SESSION_INFO_KEY = "conduct_pending_signup_notifications"

SOURCE_WEB = "web_signup"
SOURCE_CLI_TRIAL = "cli_trial"
SOURCE_LABELS = {
    SOURCE_WEB: "Browser sign-up",
    SOURCE_CLI_TRIAL: "CLI / install.sh trial",
}

SUBJECT_TEMPLATE = "New Conduct signup: {who}"
MAX_FIELD_LEN = 200
