"""Gatekeeper framework: runner isolation, dedupe, alert formatting, HTTP counters."""
from contextlib import contextmanager
from datetime import datetime, timezone

import fakeredis
import httpx
import pytest
from fastapi import FastAPI, HTTPException

from app.core.config import settings
from app.modules.gatekeeper import runner
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.registry import RegisteredRule
from app.modules.gatekeeper.types import Finding

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


@contextmanager
def _db():
    yield object()


def _rule(rid, findings=None, exc=None):
    def fn(ctx):
        if exc:
            raise exc
        return findings or []
    return RegisteredRule(rid, "test", fn)


def _f(rid="r1", sev="warning", fp="x"):
    return Finding(rid, sev, f"title {rid}", "detail", fp, {"count": 3})


def test_failing_rule_does_not_stop_others_and_alerts_once():
    sent = []
    r = fakeredis.FakeRedis()
    rules = [_rule("boom", exc=RuntimeError("x")), _rule("ok", [_f("ok")])]
    s1 = runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    s2 = runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    assert s1 == {"findings": 1, "alerted": 1, "rule_errors": 1, "actions": 0, "emailed": 0}
    assert s2["alerted"] == 0 and len(sent) == 1
    assert "title ok" in sent[0]["text"] and sent[0]["surface"] == "gatekeeper"


def test_info_findings_logged_not_alerted():
    sent = []
    s = runner.run_once(_db, redis=fakeredis.FakeRedis(), now=NOW,
                        rules=[_rule("i", [_f("i", sev="info")])], alert=lambda **kw: sent.append(kw))
    assert s["findings"] == 1 and s["alerted"] == 0 and not sent


def test_no_redis_still_alerts():
    sent = []
    runner.run_once(_db, redis=None, now=NOW, rules=[_rule("a", [_f("a")])],
                    alert=lambda **kw: sent.append(kw) or True)
    assert len(sent) == 1


def test_alert_text_capped():
    many = [_f("m", fp=str(i)) for i in range(15)]
    text = runner._format(many)
    assert "and 5 more" in text


@pytest.mark.asyncio
async def test_request_metrics_counts_and_reads(monkeypatch):
    from app.middleware.request_metrics import RequestMetricsMiddleware
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)
    server = fakeredis.FakeServer()
    app = FastAPI()

    @app.get("/ok")
    async def ok():
        return {}

    @app.get("/guard/join/{x}")
    async def bad(x: str):
        raise HTTPException(404)

    app.add_middleware(RequestMetricsMiddleware, redis_factory=lambda: fakeredis.FakeAsyncRedis(server=server))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await c.get("/ok")
        await c.get("/health")
        await c.get("/guard/join/abc")
    counts = http_counts(fakeredis.FakeRedis(server=server), datetime.now(timezone.utc), 2)
    assert counts["total"] == 2
    assert counts["s:404"] == 1
    assert any(k.startswith("p:GET ") and k.endswith(":404") for k in counts)


def test_all_rules_imports_package():
    from app.modules.gatekeeper.registry import all_rules
    assert isinstance(all_rules(), list)


def test_failed_alert_is_retried_next_pass():
    r = fakeredis.FakeRedis()
    rules = [_rule("w", [_f("w")])]
    sent = []
    s1 = runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: False)
    s2 = runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    s3 = runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    assert s1["alerted"] == 1 and s2["alerted"] == 1 and s3["alerted"] == 0 and len(sent) == 1


def test_raising_alert_does_not_crash_and_retries():
    r = fakeredis.FakeRedis()
    rules = [_rule("w", [_f("w")])]

    def boom(**kw):
        raise RuntimeError("slack down")

    runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=boom)
    sent = []
    runner.run_once(_db, redis=r, now=NOW, rules=rules, alert=lambda **kw: sent.append(kw) or True)
    assert len(sent) == 1
