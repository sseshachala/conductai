"""New-signup notification email.

Unit cases need no database. The onboarding cases run the real
``provision_workspace_for_user`` against Postgres and skip if it is down.
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve()
APPS_API = HERE.parent.parent
if str(APPS_API) not in sys.path:
    sys.path.insert(0, str(APPS_API))

from app.core.config import settings
from app.modules import signup_notify as sn
from app.modules import signup_notify_constants as C


class _Inline:
    """Run the notify thread synchronously so tests can assert on it."""

    def __init__(self, target, args=(), **_kw):
        self._t, self._a = target, args

    def start(self):
        self._t(*self._a)


def _info(**kw):
    base = {"workspace_id": "ws-1", "email": "a@example.com", "name": "Acme", "source": C.SOURCE_CLI_TRIAL,
            "created_at": datetime(2026, 12, 12, 9, 30, tzinfo=timezone.utc),
            "trial_ends_at": datetime(2026, 12, 26, tzinfo=timezone.utc)}
    base.update(kw)
    return sn.SignupInfo(**base)


class _Sess:
    def __init__(self):
        self.info = {}


@pytest.fixture()
def recips(monkeypatch):
    monkeypatch.setattr(settings, "signup_notify_emails", " hello@example.com , ops@example.com ,")
    monkeypatch.setattr(sn.threading, "Thread", _Inline)


def test_recipients_parse_comma_separated(recips):
    assert sn.recipients() == ["hello@example.com", "ops@example.com"]


def test_unset_recipients_sends_nothing(monkeypatch):
    monkeypatch.setattr(settings, "signup_notify_emails", "")
    s = _Sess()
    sn.queue_signup(s, _info())
    with patch("app.core.email.send_email") as send:
        sn.send_queued_signups(s)
    send.assert_not_called()
    assert C.SESSION_INFO_KEY not in s.info


def test_sends_one_email_per_recipient_and_clears_queue(recips):
    s = _Sess()
    sn.queue_signup(s, _info())
    with patch("app.core.email.send_email", return_value=True) as send:
        sn.send_queued_signups(s)
        sn.send_queued_signups(s)  # queue already drained: no duplicates
    assert [c.kwargs["to"] for c in send.call_args_list] == ["hello@example.com", "ops@example.com"]
    kw = send.call_args_list[0].kwargs
    assert kw["subject"] == "New Conduct signup: a@example.com"
    assert "2026-12-26" in kw["html"] and "CLI / install.sh trial" in kw["html"]


def test_render_escapes_user_fields_and_strips_header_newlines():
    subject, body = sn.render(_info(email="x@y.com\r\nBcc: evil@z", name="<script>alert(1)</script>"))
    assert "\n" not in subject and "\r" not in subject
    assert "<script>" not in body and "&lt;script&gt;" in body


def test_send_failure_never_raises(recips):
    s = _Sess()
    sn.queue_signup(s, _info())
    with patch("app.core.email.send_email", side_effect=RuntimeError("boom")):
        sn.send_queued_signups(s)  # must not raise


# ── Real onboarding path (Postgres) ─────────────────────────────────────────

def _db_is_reachable() -> bool:
    try:
        import sqlalchemy
        engine = sqlalchemy.create_engine(settings.sqlalchemy_database_url, connect_args={"connect_timeout": 3})
        with engine.connect():
            pass
        return True
    except Exception:  # noqa: BLE001 - any connection failure means skip
        return False


needs_db = pytest.mark.skipif(not _db_is_reachable(), reason="Postgres unreachable")


@pytest.fixture()
def db_user():
    from sqlalchemy import text

    from app.core.database import SessionLocal
    db = SessionLocal()
    uid = f"user_test_{uuid.uuid4().hex[:12]}"
    try:
        yield db, uid
    finally:
        db.rollback()
        db.execute(text("DELETE FROM workspaces WHERE owner_id = :u"), {"u": uid})
        db.commit()
        db.close()


@needs_db
def test_new_workspace_notifies_once_after_commit(recips, db_user):
    from app.modules.onboarding import provision_workspace_for_user
    db, uid = db_user
    with patch("app.core.email.send_email", return_value=True) as send:
        ws = provision_workspace_for_user(db, uid, email="new@example.com", source=C.SOURCE_WEB,
                                          display_name="New User")
        assert send.call_count == 0  # nothing before commit
        db.commit()
        sn.send_queued_signups(db)
        assert send.call_count == 2
        assert str(ws) in send.call_args.kwargs["html"] and "New User" in send.call_args.kwargs["html"]
        # Repeat sign-in / duplicate webhook: existing workspace, no email.
        assert provision_workspace_for_user(db, uid, email="new@example.com", source=C.SOURCE_WEB) == ws
        db.commit()
        sn.send_queued_signups(db)
        assert send.call_count == 2


@needs_db
def test_rolled_back_signup_does_not_notify(recips, db_user):
    from app.modules.onboarding import provision_workspace_for_user
    db, uid = db_user
    with patch("app.core.email.send_email", return_value=True) as send:
        provision_workspace_for_user(db, uid, email="gone@example.com", source=C.SOURCE_CLI_TRIAL)
        db.rollback()
        db.info.pop(C.SESSION_INFO_KEY, None)  # what a fresh request session looks like
        sn.send_queued_signups(db)
    send.assert_not_called()
