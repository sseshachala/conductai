"""Gatekeeper response: containment, incident threading, email, trial egress rules."""
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import fakeredis
import pytest

from app.core.config import settings
from app.modules.gatekeeper import containment, escalation, runner
from app.modules.gatekeeper import response_constants as C
from app.modules.gatekeeper.registry import RegisteredRule
from app.modules.gatekeeper.rules import trial_egress
from app.modules.gatekeeper.types import Finding, RuleContext

NOW = datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc)


def _f(rid, sev="critical", fp="x", **ev):
    return Finding(rid, sev, f"title {rid}", "detail <b>", fp, ev)


@pytest.fixture
def r():
    return fakeredis.FakeRedis()


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_containment_enabled", True)


# ── containment ────────────────────────────────────────────────────────────

def test_critical_spike_pauses_trials_once(r, on):
    a1 = containment.apply(r, [_f("signup.spike")])
    a2 = containment.apply(r, [_f("signup.spike")])
    assert [a.kind for a in a1] == [C.ACTION_PAUSE] and a2 == []
    assert r.exists(C.REDIS_TRIAL_PAUSE_KEY) and r.ttl(C.REDIS_TRIAL_PAUSE_KEY) > 0
    assert a1[0].undo == C.UNDO_RESUME


def test_warning_spike_does_not_pause(r, on):
    assert containment.apply(r, [_f("signup.spike", "warning")]) == []
    assert not r.exists(C.REDIS_TRIAL_PAUSE_KEY)


def test_domain_repeat_blocks_domain_but_never_allowlisted(r, on):
    acts = containment.apply(r, [
        _f("signup.domain_repeat", "warning", domain="GuerrillaMailBlock.com."),
        _f("signup.domain_repeat", "warning", fp="y", domain="gmail.com"),
        _f("signup.no_mx", "warning", fp="z", domains=["bad.example", "x y.com", "a/b.io"]),
    ])
    assert {(a.kind, a.target) for a in acts} == {
        (C.ACTION_BLOCK, "guerrillamailblock.com"), (C.ACTION_BLOCK, "bad.example")}
    assert {m.decode() for m in r.smembers(C.REDIS_BLOCKED_DOMAINS_KEY)} == {"guerrillamailblock.com", "bad.example"}
    assert containment.apply(r, [_f("signup.domain_repeat", "warning", domain="guerrillamailblock.com")]) == []


def test_info_findings_and_disabled_flag_do_nothing(r, on, monkeypatch):
    assert containment.apply(r, [_f("signup.disposable_domain", "info", domain="x.io")]) == []
    monkeypatch.setattr(settings, "gatekeeper_containment_enabled", False)
    assert containment.apply(r, [_f("signup.spike")]) == []
    assert containment.apply(None, [_f("signup.spike")]) == []


def test_containment_survives_redis_errors(on):
    class Boom:
        def set(self, *a, **k):
            raise ConnectionError("down")
    assert containment.apply(Boom(), [_f("signup.spike")]) == []


def test_trial_routes_honour_containment(r, on, monkeypatch):
    from app.modules.guard import trial_abuse
    monkeypatch.setattr(settings, "guard_trial_enabled", True)
    monkeypatch.undo()  # drop conftest's _state stub
    monkeypatch.setattr(settings, "guard_trial_enabled", True)
    monkeypatch.setattr(containment, "_redis", lambda: r)
    containment.reset_cache()
    assert trial_abuse.trial_enabled() and not trial_abuse.domain_blocked("a@guerrillamailblock.com")
    containment.apply(r, [_f("signup.domain_repeat", domain="guerrillamailblock.com")])
    containment.reset_cache()
    assert not trial_abuse.trial_enabled()
    assert trial_abuse.domain_blocked("a@guerrillamailblock.com")
    assert trial_abuse.domain_blocked("a@sub.guerrillamailblock.com")
    containment.main(["resume"], redis=r)
    containment.main(["unblock", "guerrillamailblock.com"], redis=r)
    containment.reset_cache()
    assert trial_abuse.trial_enabled() and not trial_abuse.domain_blocked("a@guerrillamailblock.com")


def test_cli_usage_and_status(r, capsys):
    assert containment.main(["bogus"], redis=r) == 2
    assert containment.main(["status"], redis=r) == 0
    assert "trials_paused=False" in capsys.readouterr().out


# ── escalation ─────────────────────────────────────────────────────────────

def test_format_marks_critical_and_lists_undo():
    act = containment.Action(C.ACTION_PAUSE, "anonymous_trial", "signup.spike", C.UNDO_RESUME)
    text = escalation.format_text([_f("signup.spike")], [act])
    assert text.startswith(C.CRITICAL_PREFIX) and C.UNDO_RESUME in text
    assert not escalation.format_text([_f("x", "warning")], []).startswith(C.CRITICAL_PREFIX)


def test_one_thread_per_incident(r, monkeypatch):
    calls = []

    def fake(**kw):
        calls.append(kw)
        return f"ts{len(calls)}"
    import app.modules.guard.observability.platform_slack as ps
    monkeypatch.setattr(ps, "post_platform_alert_ts", fake)
    assert escalation.post_threaded(r, surface="gatekeeper", text="first")
    assert escalation.post_threaded(r, surface="gatekeeper", text=f"{C.CRITICAL_PREFIX} more")
    assert escalation.post_threaded(r, surface="gatekeeper", text="third")
    assert [c["thread_ts"] for c in calls] == [None, "ts1", "ts1"]
    assert [c["broadcast"] for c in calls] == [False, True, False]
    r.delete(C.REDIS_THREAD_KEY)  # incident went quiet
    escalation.post_threaded(r, surface="gatekeeper", text="new incident")
    assert calls[-1]["thread_ts"] is None


def test_failed_slack_post_reports_false(r, monkeypatch):
    import app.modules.guard.observability.platform_slack as ps
    monkeypatch.setattr(ps, "post_platform_alert_ts", lambda **kw: None)
    assert escalation.post_threaded(r, surface="gatekeeper", text="x") is False
    assert not r.exists(C.REDIS_THREAD_KEY)


def test_email_critical_only_rate_limited_and_escaped(r, monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_alert_emails", "hello@conductai.ai, ops@example.com")
    sent = []
    send = lambda **kw: sent.append(kw) or True
    assert escalation.email(r, [_f("x", "warning")], [], send=send) == 0
    assert escalation.email(r, [_f("signup.spike")], [], send=send) == 2
    assert {s["to"] for s in sent} == {"hello@conductai.ai", "ops@example.com"}
    assert "&lt;b&gt;" in sent[0]["html"] and "<b>" not in sent[0]["html"].split("</h3>", 1)[1].split("detail")[1][:4]
    assert sent[0]["subject"].startswith(f"{C.EMAIL_SUBJECT_PREFIX} CRITICAL")
    assert escalation.email(r, [_f("signup.spike", fp="y")], [], send=send) == 0  # within interval
    act = containment.Action(C.ACTION_BLOCK, "bad.example", "signup.domain_repeat", "undo")
    assert escalation.email(r, [], [act], send=send) == 2  # actions bypass the interval
    assert "ACTION" in sent[-1]["subject"]


def test_email_disabled_without_recipients_and_survives_errors(r, monkeypatch):
    assert escalation.email(r, [_f("signup.spike")], [], send=lambda **kw: True) == 0
    monkeypatch.setattr(settings, "gatekeeper_alert_emails", "hello@conductai.ai")
    def boom(**kw):
        raise RuntimeError("smtp")
    assert escalation.email(r, [_f("signup.spike")], [], send=boom) == 0


# ── runner wiring ──────────────────────────────────────────────────────────

@contextmanager
def _db():
    yield object()


def test_run_once_contains_alerts_and_emails(r, on, monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_alert_emails", "hello@conductai.ai")
    rule = RegisteredRule("signup.domain_repeat", "t",
                          lambda ctx: [_f("signup.domain_repeat", domain="guerrillamailblock.com")])
    texts, mails = [], []
    s = runner.run_once(_db, redis=r, now=NOW, rules=[rule],
                        alert=lambda **kw: texts.append(kw["text"]) or True,
                        send_email=lambda **kw: mails.append(kw) or True)
    assert s["actions"] == 2 and s["alerted"] == 1 and s["emailed"] == 1
    assert "domain_blocked `guerrillamailblock.com`" in texts[0] and "trials_paused" in texts[0]
    s2 = runner.run_once(_db, redis=r, now=NOW, rules=[rule],
                         alert=lambda **kw: texts.append(kw["text"]) or True,
                         send_email=lambda **kw: mails.append(kw) or True)
    assert s2["actions"] == 0 and s2["alerted"] == 0 and len(texts) == 1 and len(mails) == 1


# ── trial egress rules ─────────────────────────────────────────────────────

class _DB:
    def __init__(self, rows):
        self.rows, self.params = rows, []

    def execute(self, _q, params):
        self.params.append(params)
        return SimpleNamespace(fetchall=lambda: self.rows)


def _ctx(rows):
    return RuleContext(db=_DB(rows), redis=None, now=NOW, http_counts=lambda m: {})


def test_egress_config_severity_by_service():
    rows = [SimpleNamespace(workspace_id="w1", service="proxy_config", n=4, max_rev=32),
            SimpleNamespace(workspace_id="w2", service="webhook", n=1, max_rev=1)]
    out = trial_egress.trial_egress_config(_ctx(rows))
    assert [(f.severity, f.evidence["service"]) for f in out] == [("critical", "proxy_config"), ("warning", "webhook")]
    assert "32" in out[0].detail


def test_custom_upstream_refused_is_critical():
    ctx = _ctx([SimpleNamespace(workspace_id="w1", n=14)])
    out = trial_egress.trial_custom_upstream_refused(ctx)
    assert out[0].severity == "critical" and out[0].evidence == {"workspace_id": "w1", "refused": 14}
    assert ctx.db.params[0]["rid"] == "trial-custom-upstream"


def test_many_ips_never_leaks_addresses(monkeypatch):
    monkeypatch.setattr(settings, "gatekeeper_trial_many_ips", 20)
    rows = [SimpleNamespace(workspace_id="w1", ips=97, n=116, plan="free_trial"),
            SimpleNamespace(workspace_id="w2", ips=25, n=40, plan="team")]
    out = trial_egress.usage_many_ips(_ctx(rows))
    assert [f.severity for f in out] == ["critical", "warning"]
    assert out[0].evidence["distinct_ips"] == 97 and "." not in out[0].detail.split("IPs")[0]


def test_new_rules_registered_and_trigger_pause():
    from app.modules.gatekeeper.registry import all_rules
    ids = {x.id for x in all_rules()}
    assert {"trial.egress_config", "trial.custom_upstream_refused", "usage.many_ips"} <= ids
    assert {"trial.egress_config", "trial.custom_upstream_refused"} <= C.PAUSE_ON_CRITICAL
