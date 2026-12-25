"""Escalation: one Slack thread per incident, and email for critical findings.

The first alert of an incident posts a parent message; later alerts reply in
its thread (critical replies are also broadcast to the channel) until the
incident has been quiet for ``gatekeeper_incident_quiet_seconds``. Critical
findings and every containment action are also emailed to
``gatekeeper_alert_emails``, at most once per ``gatekeeper_email_min_interval_seconds``
unless a new containment action happened.
"""
from __future__ import annotations

import html
import time
from typing import Any

import structlog

from app.core.config import settings
from app.modules.gatekeeper import constants as GC
from app.modules.gatekeeper import response_constants as C
from app.modules.gatekeeper.containment import Action
from app.modules.gatekeeper.types import Finding

log = structlog.get_logger(__name__)


def _s(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def is_critical(findings: list[Finding], actions: list[Action]) -> bool:
    return bool(actions) or any(f.severity == "critical" for f in findings)


def format_text(findings: list[Finding], actions: list[Action]) -> str:
    head = C.CRITICAL_PREFIX if is_critical(findings, actions) else ":rotating_light:"
    lines = [f"{head} Gatekeeper: {len(findings)} new finding(s)"
             + (f", {len(actions)} automatic action(s)" if actions else "")]
    for a in actions:
        lines.append(f"• :shield: {a.kind} `{a.target}` (by {a.reason}). Undo: `{a.undo}`")
    for f in findings[: GC.SLACK_MAX_FINDINGS_PER_RUN]:
        lines.append(f"• [{f.severity}] {f.title} ({f.rule_id})\n   {f.detail[: GC.DETAIL_MAX_CHARS]}")
    if len(findings) > GC.SLACK_MAX_FINDINGS_PER_RUN:
        lines.append(f"…and {len(findings) - GC.SLACK_MAX_FINDINGS_PER_RUN} more (see gatekeeper.finding logs)")
    return "\n".join(lines)


def post_threaded(redis: Any, *, surface: str, text: str) -> bool:
    """Post into the open incident thread, or open one. True when delivered."""
    from app.modules.guard.observability.platform_slack import post_platform_alert_ts

    quiet = settings.gatekeeper_incident_quiet_seconds
    parent = None
    if redis is not None:
        try:
            raw = redis.get(C.REDIS_THREAD_KEY)
            parent = _s(raw) if raw else None
        except Exception:  # noqa: BLE001 - no Redis: post standalone
            parent = None
    ts = post_platform_alert_ts(surface=surface, text=text, thread_ts=parent,
                                broadcast=bool(parent) and text.startswith(C.CRITICAL_PREFIX))
    if ts is None:
        return False
    if redis is not None:
        try:
            redis.set(C.REDIS_THREAD_KEY, parent or ts, ex=quiet)
        except Exception as exc:  # noqa: BLE001 - next alert just opens a new thread
            log.warning(GC.ALERT_FAILED_EVENT, stage="thread_store", error_type=type(exc).__name__)
    return True


def _recipients() -> list[str]:
    return [e.strip() for e in (settings.gatekeeper_alert_emails or "").split(",") if "@" in e]


def _email_html(findings: list[Finding], actions: list[Action]) -> str:
    e = html.escape
    parts = ["<h2>Conduct gatekeeper</h2>"]
    if actions:
        parts.append("<h3>Automatic actions</h3><ul>")
        parts += [f"<li><b>{e(a.kind)}</b> <code>{e(a.target)}</code> (triggered by {e(a.reason)})"
                  f"<br>Undo: <code>{e(a.undo)}</code></li>" for a in actions]
        parts.append("</ul>")
    parts.append("<h3>Findings</h3><ul>")
    parts += [f"<li><b>[{e(f.severity)}] {e(f.title)}</b> ({e(f.rule_id)})<br>{e(f.detail[: GC.DETAIL_MAX_CHARS])}</li>"
              for f in findings[: C.EMAIL_MAX_FINDINGS]]
    if len(findings) > C.EMAIL_MAX_FINDINGS:
        parts.append(f"<li>…and {len(findings) - C.EMAIL_MAX_FINDINGS} more in the gatekeeper.finding logs</li>")
    parts.append("</ul>")
    return "".join(parts)


def _email_due(redis: Any, actions: list[Action]) -> bool:
    if actions or redis is None:
        return True
    try:
        return bool(redis.set(C.REDIS_EMAIL_LAST_KEY, str(int(time.time())), nx=True,
                              ex=settings.gatekeeper_email_min_interval_seconds))
    except Exception:  # noqa: BLE001
        return True


def email(redis: Any, findings: list[Finding], actions: list[Action], *, send: Any = None) -> int:
    """Email critical findings and containment actions. Returns emails sent."""
    floor = GC.SEVERITIES.index(settings.gatekeeper_email_min_severity)
    picked = [f for f in findings if GC.SEVERITIES.index(f.severity) >= floor]
    to = _recipients()
    if not to or not (picked or actions):
        return 0
    if not _email_due(redis, actions):
        log.info(C.EMAIL_SKIPPED_EVENT, findings=len(picked))
        return 0
    if send is None:
        from app.core.email import send_email as send
    top = actions[0].kind if actions else picked[0].title
    subject = (f"{C.EMAIL_SUBJECT_PREFIX} {'ACTION' if actions else 'CRITICAL'}: {top}"
               + (f" (+{len(picked) + len(actions) - 1} more)" if len(picked) + len(actions) > 1 else ""))
    body = _email_html(picked, actions)
    sent = 0
    for addr in to:
        try:
            ok = bool(send(to=addr, subject=subject[:200], html=body))
        except Exception:  # noqa: BLE001 - email must not stop the loop
            ok = False
        sent += ok
        log.info(C.EMAIL_SENT_EVENT if ok else C.EMAIL_FAILED_EVENT,
                 recipient_domain=addr.rsplit("@", 1)[-1], findings=len(picked), actions=len(actions))
    return sent
