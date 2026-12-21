"""Email the team when a new user gets their first workspace.

Recipients come from ``SIGNUP_NOTIFY_EMAILS`` (comma-separated). Unset means
no email. Onboarding queues the signup on the session; the caller sends after
its ``db.commit()`` so a rolled-back signup never notifies. Sending runs on a
daemon thread and never raises into the signup request.
"""
from __future__ import annotations

import html
import threading
from dataclasses import dataclass
from datetime import datetime

import structlog
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules import signup_notify_constants as C

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SignupInfo:
    workspace_id: str
    email: str | None
    name: str | None
    source: str
    created_at: datetime
    trial_ends_at: datetime | None


def recipients() -> list[str]:
    raw = settings.signup_notify_emails or ""
    return [a.strip() for a in raw.split(",") if a.strip()]


def queue_signup(db: Session, info: SignupInfo) -> None:
    db.info.setdefault(C.SESSION_INFO_KEY, []).append(info)


def send_queued_signups(db: Session) -> None:
    """Call right after ``db.commit()``. Never raises."""
    pending = db.info.pop(C.SESSION_INFO_KEY, None) or []
    if pending:
        from app.modules.gatekeeper.signup_counters import record_signup_email
        for info in pending:
            record_signup_email(info.email)  # domain only, for gatekeeper signup rules
    if not pending or not recipients():
        return
    for info in pending:
        threading.Thread(target=_send, args=(info,), daemon=True, name="signup-notify").start()


def _clip(value: str | None) -> str:
    return html.escape((value or "-")[: C.MAX_FIELD_LEN])


def render(info: SignupInfo) -> tuple[str, str]:
    who = (info.email or info.name or info.workspace_id)[: C.MAX_FIELD_LEN]
    subject = C.SUBJECT_TEMPLATE.format(who=who).replace("\r", " ").replace("\n", " ")
    ends = info.trial_ends_at.strftime("%Y-%m-%d") if info.trial_ends_at else "-"
    rows = [
        ("Email", _clip(info.email)),
        ("Name / company", _clip(info.name)),
        ("Signed up via", _clip(C.SOURCE_LABELS.get(info.source, info.source))),
        ("Time (UTC)", _clip(info.created_at.strftime("%Y-%m-%d %H:%M"))),
        ("Trial ends", _clip(ends)),
        ("Workspace", _clip(info.workspace_id)),
    ]
    body = "".join(
        f"<tr><td style='padding:4px 12px 4px 0;color:#666'>{k}</td><td>{v}</td></tr>"
        for k, v in rows
    )
    return subject, f"<p>A new user signed up for Conduct.</p><table>{body}</table>"


def _send(info: SignupInfo) -> None:
    from app.core.email import send_email

    try:
        subject, body = render(info)
        for to in recipients():
            ok = send_email(to=to, subject=subject, html=body)
            log.info("signup_notify.sent" if ok else "signup_notify.not_sent",
                     workspace_id=info.workspace_id, source=info.source)
    except Exception as exc:  # noqa: BLE001 - never break signup
        log.warning("signup_notify.failed", workspace_id=info.workspace_id,
                    error=type(exc).__name__)
