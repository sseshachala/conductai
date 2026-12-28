"""Run every registered rule, log findings, alert new ones once, survive failures."""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import structlog

from app.core.config import settings
from app.modules.gatekeeper import constants as C
from app.modules.gatekeeper import containment, escalation
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.registry import RegisteredRule, all_rules
from app.modules.gatekeeper.types import Finding, RuleContext

log = structlog.get_logger(__name__)


def _redis() -> Any:
    try:
        import redis as _r
        return _r.Redis.from_url(settings.redis_url, socket_timeout=2, socket_connect_timeout=2)
    except Exception:  # noqa: BLE001 - detectors degrade without Redis
        return None


def _alertable(f: Finding) -> bool:
    return C.SEVERITIES.index(f.severity) >= C.SEVERITIES.index(C.ALERT_MIN_SEVERITY)


def _first_sighting(redis: Any, f: Finding) -> bool:
    """True the first time a fingerprint is seen within the dedupe window.

    Without Redis every finding counts as new (over-alerting beats silence).
    """
    if redis is None:
        return True
    try:
        return bool(redis.set(_dedupe_key(f), "1", nx=True, ex=settings.gatekeeper_dedupe_seconds))
    except Exception:  # noqa: BLE001
        return True


def _dedupe_key(f: Finding) -> str:
    return f"{C.REDIS_DEDUPE_PREFIX}:{f.rule_id}:{f.fingerprint}"


def _send(alert: Callable[..., bool], findings: list[Finding], actions: list | None = None) -> bool:
    """True only when the alert was delivered."""
    try:
        return alert(surface=C.ALERT_SURFACE, text=_format(findings, actions or [])) is not False
    except Exception:  # noqa: BLE001 - a failed alert must not kill the loop
        return False


def _forget(redis: Any, findings: list[Finding]) -> None:
    if redis is None:
        return
    try:
        redis.delete(*[_dedupe_key(f) for f in findings])
    except Exception as exc:  # noqa: BLE001
        log.warning(C.ALERT_FAILED_EVENT, stage="dedupe_clear", error_type=type(exc).__name__)


def _format(findings: list[Finding], actions: list | None = None) -> str:
    return escalation.format_text(findings, actions or [])


def run_once(
    db_factory: Callable[[], Any],
    *,
    redis: Any = None,
    now: datetime | None = None,
    rules: list[RegisteredRule] | None = None,
    alert: Callable[..., bool] | None = None,
    send_email: Callable[..., bool] | None = None,
) -> dict[str, int]:
    """One detector pass. Each rule gets its own session; a failing rule never stops the rest.

    After detection: containment (pause trials / block domains), one Slack
    thread per incident, and email for critical findings and actions.
    """
    now = now or datetime.now(timezone.utc)
    if alert is None:
        def alert(*, surface: str, text: str) -> bool:
            return escalation.post_threaded(redis, surface=surface, text=text)
    findings: list[Finding] = []
    errors = 0
    for r in rules if rules is not None else all_rules():
        try:
            with db_factory() as db:
                ctx = RuleContext(db=db, redis=redis, now=now,
                                  http_counts=lambda m: http_counts(redis, now, m))
                out = list(r(ctx) or [])
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log.error(C.RULE_ERROR_EVENT, rule_id=r.id, error_type=type(exc).__name__)
            continue
        for f in out:
            log.warning(C.FINDING_EVENT, rule_id=f.rule_id, severity=f.severity, title=f.title,
                        fingerprint=f.fingerprint, evidence=f.evidence)
        findings.extend(out)
    actions = containment.apply(redis, findings)
    new = [f for f in findings if _alertable(f) and _first_sighting(redis, f)]
    if (new or actions) and not _send(alert, new, actions):
        _forget(redis, new)  # retry next pass instead of staying silent for the dedupe window
        log.warning(C.ALERT_FAILED_EVENT, findings=len(new))
    emailed = escalation.email(redis, new, actions, send=send_email) if (new or actions) else 0
    summary = {"findings": len(findings), "alerted": len(new), "rule_errors": errors,
               "actions": len(actions), "emailed": emailed}
    log.info(C.RUN_EVENT, **summary)
    return summary


def gatekeeper_loop() -> None:
    """Worker daemon: run all rules every GATEKEEPER_INTERVAL_SECONDS."""
    from app.core.database import SessionLocal
    interval = max(30, settings.gatekeeper_interval_seconds)
    log.info("gatekeeper.started", interval_seconds=interval)
    while True:
        time.sleep(interval)
        if not settings.gatekeeper_enabled:
            continue
        try:
            run_once(SessionLocal, redis=_redis())
        except Exception:
            log.exception("gatekeeper.loop_error")
