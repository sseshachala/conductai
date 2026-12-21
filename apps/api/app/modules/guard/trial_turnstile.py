"""Cloudflare Turnstile human check for the anonymous CLI trial.

Flow: the emailed link opens the web page /onboard/verify?ct=..., which runs
the Turnstile widget and POSTs the widget token to /guard/trial/verify-human.
That endpoint calls `verify_token` and, on success, marks the challenge
human-verified (trial_challenges.mark_human) without consuming it. The CLI
then redeems the same ct; /redeem refuses unless the mark is present and
`required()` is true.
"""
from __future__ import annotations

import httpx
import structlog

from app.core.config import settings
from app.modules.guard import trial_turnstile_constants as C

log = structlog.get_logger(__name__)


def required() -> bool:
    """Turnstile is mandatory when a secret is set or outside local environments.

    Outside local with no secret, nothing can pass the check, so the trial
    fails closed rather than silently dropping the human check.
    """
    return bool(settings.turnstile_secret_key) or not settings.is_local_environment


def secret_configured() -> bool:
    if settings.turnstile_secret_key:
        return True
    if not settings.is_local_environment:
        log.warning(C.LOG_EVENT_SECRET_MISSING, note="trial human check refuses every request")
    return False


def verify_token(token: str, remote_ip: str | None) -> bool:
    """Validate a widget token with Cloudflare siteverify. Any error fails closed."""
    secret = settings.turnstile_secret_key
    if not secret or not token or len(token) > C.MAX_TOKEN_LENGTH:
        return False
    data = {"secret": secret, "response": token}
    if remote_ip and remote_ip != "unknown":
        data["remoteip"] = remote_ip
    try:
        resp = httpx.post(C.SITEVERIFY_URL, data=data, timeout=C.SITEVERIFY_TIMEOUT_SECONDS)
        if resp.status_code != 200:
            log.warning(C.LOG_EVENT_SITEVERIFY_ERROR, status=resp.status_code)
            return False
        body = resp.json()
    except Exception as exc:  # noqa: BLE001 - timeout, connection error, bad JSON: fail closed
        log.warning(C.LOG_EVENT_SITEVERIFY_ERROR, err=exc.__class__.__name__)
        return False
    if not isinstance(body, dict) or body.get("success") is not True:
        codes = body.get("error-codes") if isinstance(body, dict) else None
        log.info(C.LOG_EVENT_SITEVERIFY_REJECTED, error_codes=codes)
        return False
    allowed = _allowed_hostnames()
    hostname = str(body.get("hostname") or "").lower()
    if allowed and hostname not in allowed:
        log.warning(C.LOG_EVENT_SITEVERIFY_REJECTED, error_codes=["hostname-mismatch"], hostname=hostname[:100])
        return False
    return True


def _allowed_hostnames() -> set[str]:
    raw = settings.turnstile_allowed_hostnames or ""
    hosts = {h.strip().lower() for h in raw.split(",") if h.strip()}
    if hosts and settings.is_local_environment:
        hosts |= set(C.LOCAL_HOSTNAMES)
    return hosts
