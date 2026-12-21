"""Constants for anonymous-trial abuse controls (see trial_abuse.py)."""
from __future__ import annotations

# Disposable / throwaway inbox providers. Blocked for the anonymous CLI trial
# only (normal Clerk sign-up has its own controls). Extend at runtime with
# GUARD_TRIAL_BLOCKED_EMAIL_DOMAINS (comma separated). Subdomains match too.
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = frozenset({
    "euploading.com",
    "mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com",
    "grr.la", "10minutemail.com", "10minutemail.net", "temp-mail.org", "tempmail.com",
    "tempmail.net", "tempmailo.com", "tempail.com", "tempr.email", "yopmail.com",
    "yopmail.net", "trashmail.com", "trashmail.de", "getnada.com", "nada.email",
    "maildrop.cc", "dispostable.com", "throwawaymail.com", "mohmal.com",
    "emailondeck.com", "mailnesia.com", "fakeinbox.com", "spamgourmet.com",
    "mintemail.com", "moakt.com", "inboxkitten.com", "burnermail.io",
    "1secmail.com", "1secmail.net", "1secmail.org", "mail.tm", "mail.gw",
    "mailpoof.com", "emailfake.com", "fakemail.net", "spambox.us", "mytemp.email",
    "linshiyouxiang.net", "tmpmail.org", "tmpmail.net", "discard.email",
})

LOG_EVENT_BLOCKED_DOMAIN = "guard.trial.blocked_email_domain"
LOG_EVENT_PAUSED = "guard.trial.paused"
PAUSED_DETAIL = "trial_signups_paused"
