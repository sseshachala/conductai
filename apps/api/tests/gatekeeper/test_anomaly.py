"""Gatekeeper Phase 3: anomaly.metric_spike and anomaly.traffic_drop."""
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.gatekeeper import baseline, runner
from app.modules.gatekeeper import baseline_constants as B
from app.modules.gatekeeper import constants as C
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.registry import all_rules
from app.modules.gatekeeper.rules import anomaly
from app.modules.gatekeeper.types import RuleContext

NOW = datetime(2026, 12, 21, 3, 5, tzinfo=timezone.utc)    # Monday 03:05 UTC (incident night)
BUCKET = baseline.bucket_start(NOW) - 3600                  # last complete hour: 02:00-03:00
NORMAL = {
    B.METRIC_HTTP_TOTAL: 600, B.METRIC_HTTP_4XX: 40, B.METRIC_HTTP_5XX: 2, B.METRIC_HTTP_AUTH: 10,
    B.METRIC_NEW_WORKSPACES: 1, B.METRIC_NEW_AGENT_IDENTITIES: 3, B.METRIC_GATEWAY_REQUESTS: 400,
}
DB_METRICS = {
    "FROM workspaces WHERE": B.METRIC_NEW_WORKSPACES,
    "FROM agent_identities": B.METRIC_NEW_AGENT_IDENTITIES,
    "guard_audit_events": B.METRIC_GATEWAY_REQUESTS,
}


class FakeDB:
    def __init__(self, values, fail=()):
        self.values, self.fail, self.calls = values, set(fail), []

    def execute(self, stmt, params):
        sql = str(stmt)
        metric = next(m for frag, m in DB_METRICS.items() if frag in sql)
        self.calls.append(metric)
        if metric in self.fail:
            raise RuntimeError("relation missing")
        assert "start" in params and "end" in params
        value = self.values[metric]
        return type("R", (), {"scalar": lambda self: value})()

    def rollback(self):
        pass


class Down:
    def __getattr__(self, name):
        def boom(*a, **k):
            raise ConnectionError("down")
        return boom


def _seed(r, weeks=4, override=None):
    """Hourly history for every metric before BUCKET; ~1 workspace/hour, wobbling 0..2."""
    for i in range(weeks * 168, 0, -1):
        b = BUCKET - i * 3600
        for m, v in NORMAL.items():
            val = (override or {}).get(m, v)
            if m == B.METRIC_NEW_WORKSPACES:
                val = (0, 1, 1, 2)[i % 4]
            baseline.record(r, m, b, val)


def _http(r, start_epoch, minutes, total, statuses=None):
    def share(n, k):                                         # spread n over minutes, remainder first
        return n // minutes + (n % minutes if k == 0 else 0)
    for k in range(minutes):
        key = f"{C.REDIS_HTTP_PREFIX}:{start_epoch // 60 + k}"
        r.hset(key, C.HTTP_FIELD_TOTAL, share(total, k))
        for s, n in (statuses or {}).items():
            r.hset(key, f"{C.HTTP_FIELD_STATUS}{s}", share(n, k))


def _ctx(r, db, now=NOW):
    return RuleContext(db=db, redis=r, now=now, http_counts=lambda m: http_counts(r, now, m))


def _hour(r, values):
    _http(r, BUCKET, 60, values[B.METRIC_HTTP_TOTAL],
          {404: values[B.METRIC_HTTP_4XX] - values[B.METRIC_HTTP_AUTH], 401: values[B.METRIC_HTTP_AUTH],
           500: values[B.METRIC_HTTP_5XX]})


def test_incident_replay_30_workspaces_in_an_hour_is_critical():
    r = fakeredis.FakeRedis()
    _seed(r)
    _hour(r, NORMAL)
    out = anomaly.metric_spike(_ctx(r, FakeDB({**NORMAL, B.METRIC_NEW_WORKSPACES: 30})))
    assert [f.evidence["metric"] for f in out] == [B.METRIC_NEW_WORKSPACES]
    f = out[0]
    assert f.severity == "critical" and f.rule_id == "anomaly.metric_spike"
    assert f.evidence["method"] == B.METHOD_WEEKLY and f.evidence["score"] > 10
    assert f.fingerprint == f"{B.METRIC_NEW_WORKSPACES}:{BUCKET}"
    assert "@" not in f.detail


def test_benign_hour_does_not_alert_and_history_accumulates():
    r = fakeredis.FakeRedis()
    _seed(r)
    _hour(r, NORMAL)
    assert anomaly.metric_spike(_ctx(r, FakeDB(NORMAL))) == []
    for m, v in NORMAL.items():
        assert baseline.recorded_value(r, m, BUCKET) == v


def test_http_metrics_split_by_status():
    r = fakeredis.FakeRedis()
    _seed(r)
    spike = {**NORMAL, B.METRIC_HTTP_TOTAL: 6000, B.METRIC_HTTP_4XX: 3000, B.METRIC_HTTP_AUTH: 2400}
    _hour(r, spike)
    out = anomaly.metric_spike(_ctx(r, FakeDB(NORMAL)))
    assert {f.evidence["metric"] for f in out} == {
        B.METRIC_HTTP_TOTAL, B.METRIC_HTTP_4XX, B.METRIC_HTTP_AUTH}


def test_small_spike_below_floor_does_not_alert():
    r = fakeredis.FakeRedis()
    _seed(r)
    _hour(r, NORMAL)
    out = anomaly.metric_spike(_ctx(r, FakeDB({**NORMAL, B.METRIC_NEW_WORKSPACES: 8})))
    assert out == []                                         # high z, but under the 10/hour floor


def test_recording_is_idempotent_across_five_minute_runs():
    r = fakeredis.FakeRedis()
    _hour(r, NORMAL)
    db = FakeDB(NORMAL)
    for minutes in (5, 10, 15):
        anomaly.metric_spike(_ctx(r, db, NOW.replace(minute=minutes)))
    assert len(db.calls) == 3                                # each DB metric computed once
    _, _, recent = baseline.history(r, B.METRIC_HTTP_TOTAL, BUCKET + 3600)
    assert recent == [600.0]


def test_cold_start_records_but_never_alerts():
    r = fakeredis.FakeRedis()
    _hour(r, NORMAL)
    out = anomaly.metric_spike(_ctx(r, FakeDB({**NORMAL, B.METRIC_NEW_WORKSPACES: 30})))
    assert out == []
    assert baseline.recorded_value(r, B.METRIC_NEW_WORKSPACES, BUCKET) == 30


def test_missing_gateway_source_skips_only_that_metric():
    r = fakeredis.FakeRedis()
    _hour(r, NORMAL)
    anomaly.metric_spike(_ctx(r, FakeDB(NORMAL, fail={B.METRIC_GATEWAY_REQUESTS})))
    assert baseline.recorded_value(r, B.METRIC_GATEWAY_REQUESTS, BUCKET) is None
    assert baseline.recorded_value(r, B.METRIC_NEW_WORKSPACES, BUCKET) == 1


def test_drop_to_zero_in_busy_hour_warns():
    r = fakeredis.FakeRedis()
    _seed(r, override={B.METRIC_HTTP_TOTAL: 1000})
    for m in range(4):                                       # 03:00 slot was busy in prior weeks
        baseline.record(r, B.METRIC_HTTP_TOTAL, BUCKET + 3600 - (m + 1) * 7 * 86400, 1000)
    now = NOW.replace(minute=20)
    out = anomaly.traffic_drop(_ctx(r, FakeDB(NORMAL), now))
    assert len(out) == 1 and out[0].severity == "warning" and out[0].rule_id == "anomaly.traffic_drop"
    _http(r, int(now.timestamp()) // 60 * 60 - 15 * 60, 15, 250)   # normal pace: ~1000/hour
    assert anomaly.traffic_drop(_ctx(r, FakeDB(NORMAL), now)) == []


def test_drop_ignored_for_quiet_hours_and_cold_start():
    r = fakeredis.FakeRedis()
    assert anomaly.traffic_drop(_ctx(r, FakeDB(NORMAL))) == []           # no history
    _seed(r, override={B.METRIC_HTTP_TOTAL: 50})
    assert anomaly.traffic_drop(_ctx(r, FakeDB(NORMAL))) == []           # normally quiet


def test_redis_down_no_findings_no_crash():
    db = FakeDB({**NORMAL, B.METRIC_NEW_WORKSPACES: 30})
    for redis in (None, Down()):
        assert anomaly.metric_spike(_ctx(redis, db)) == []
        assert anomaly.traffic_drop(_ctx(redis, db)) == []
    rules = [x for x in all_rules() if x.id.startswith("anomaly.")]
    assert {x.id for x in rules} == {"anomaly.metric_spike", "anomaly.traffic_drop"}

    @contextmanager
    def factory():
        yield db
    s = runner.run_once(factory, redis=Down(), now=NOW, rules=rules, alert=lambda **kw: True)
    assert s == {"findings": 0, "alerted": 0, "rule_errors": 0, "actions": 0, "emailed": 0}


# --- real Postgres: the SQL itself ----------------------------------------

@pytest.fixture
def pg():
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL")
    schema = "gk_anomaly_" + uuid.uuid4().hex[:12]
    admin = create_engine(url)
    with admin.begin() as c:
        c.execute(CreateSchema(schema))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as c:
            c.execute(text("CREATE TABLE workspaces (id uuid PRIMARY KEY, created_at timestamptz NOT NULL)"))
            c.execute(text("CREATE TABLE agent_identities (id varchar(36) PRIMARY KEY, "
                           "workspace_id uuid, created_at timestamptz NOT NULL)"))
            c.execute(text("CREATE TABLE guard_audit_events (id uuid PRIMARY KEY, workspace_id uuid, "
                           "source varchar(20), ts timestamptz)"))
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as c:
            c.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_db_sources_count_the_bucket_only(pg):
    start = datetime.fromtimestamp(BUCKET, tz=timezone.utc)
    inside, before = start + timedelta(minutes=30), start - timedelta(minutes=1)
    with Session(pg) as db:
        ws = [uuid.uuid4() for _ in range(3)]
        for i, w in enumerate(ws):
            db.execute(text("INSERT INTO workspaces VALUES (:id, :t)"), {"id": w, "t": inside if i else before})
        for t in (inside, inside, before):
            db.execute(text("INSERT INTO agent_identities VALUES (:id, :w, :t)"),
                       {"id": str(uuid.uuid4()), "w": ws[0], "t": t})
        for w, src, t in ((ws[0], "gateway", inside), (ws[1], "proxy", inside),
                          (ws[1], "hook", inside), (ws[2], "gateway", before)):
            db.execute(text("INSERT INTO guard_audit_events VALUES (:id, :w, :s, :t)"),
                       {"id": uuid.uuid4(), "w": w, "s": src, "t": t})
        ctx = RuleContext(db=db, redis=None, now=NOW, http_counts=lambda m: {})
        got = anomaly._collect(ctx, start, start + timedelta(hours=1), {
            B.METRIC_NEW_WORKSPACES, B.METRIC_NEW_AGENT_IDENTITIES, B.METRIC_GATEWAY_REQUESTS})
    assert got == {B.METRIC_NEW_WORKSPACES: 2, B.METRIC_NEW_AGENT_IDENTITIES: 2,
                   B.METRIC_GATEWAY_REQUESTS: 2}
