"""Abuse controls for the anonymous CLI trial: kill switch and domain blocklist."""
from __future__ import annotations

from app.core.config import settings
from app.modules.guard import trial_abuse_constants as C


def trial_enabled() -> bool:
    """False when ops paused trials (env) or the gatekeeper auto-paused them (Redis)."""
    if not settings.guard_trial_enabled:
        return False
    from app.modules.gatekeeper.containment import trials_paused
    return not trials_paused()


def _extra_domains() -> set[str]:
    raw = settings.guard_trial_blocked_email_domains or ""
    return {d.strip().lower().lstrip("@").rstrip(".") for d in raw.split(",") if d.strip()}


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower().rstrip(".") if "@" in email else ""


def domain_blocked(email: str) -> bool:
    """True when the address is on the disposable list or the configured blocklist.

    Matches the domain itself and any subdomain of a listed domain.
    """
    domain = email_domain(email)
    if not domain:
        return False
    from app.modules.gatekeeper.containment import blocked_domains
    blocked = C.DISPOSABLE_EMAIL_DOMAINS | _extra_domains() | blocked_domains()
    parts = domain.split(".")
    return any(".".join(parts[i:]) in blocked for i in range(len(parts) - 1))
