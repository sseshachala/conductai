"""Phase 3: adaptive-baseline anomaly rules (prefix ``anomaly.``).

``anomaly.metric_spike`` records platform metrics for the last complete hour
into the Redis baseline store (once per bucket), then flags values far above
their baseline. ``anomaly.traffic_drop`` flags http_total collapsing to near
zero during a normally busy hour. Both stay silent on cold start and when
Redis is missing or failing. See docs/reference/gatekeeper.md (Phase 3).
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import structlog
from sqlalchemy import text

from app.core.config import settings
from app.modules.gatekeeper import baseline
from app.modules.gatekeeper import baseline_constants as B
from app.modules.gatekeeper import constants as C
from app.modules.gatekeeper.metrics import http_counts
from app.modules.gatekeeper.registry import rule
from app.modules.gatekeeper.types import Finding, RuleContext

log = structlog.get_logger(__name__)

SPIKE_RULE = "anomaly.metric_spike"
DROP_RULE = "anomaly.traffic_drop"

_COUNT_WORKSPACES = text(
    "SELECT count(*) FROM workspaces WHERE created_at >= :start AND created_at < :end")
_COUNT_AGENT_IDENTITIES = text(
    "SELECT count(*) FROM agent_identities WHERE created_at >= :start AND created_at < :end")
# guard_audit_events has no RLS; the lateral join probes the
# (workspace_id, source, ts) index per workspace instead of scanning the table.
_COUNT_GATEWAY = text(
    "SELECT COALESCE(SUM(x.c), 0) FROM workspaces w CROSS JOIN LATERAL ("
    " SELECT count(*) AS c FROM guard_audit_events e"
    " WHERE e.workspace_id = w.id AND e.source = ANY(:sources)"
    " AND e.ts >= :start AND e.ts < :end) x")


def _http_metrics(counts: dict[str, int]) -> dict[str, float]:
    def status_sum(pred: Callable[[int], bool]) -> int:
        total = 0
        for k, v in counts.items():
            if k.startswith(C.HTTP_FIELD_STATUS):
                try:
                    if pred(int(k[len(C.HTTP_FIELD_STATUS):])):
                        total += v
                except ValueError:
                    continue
        return total
    return {
        B.METRIC_HTTP_TOTAL: float(counts.get(C.HTTP_FIELD_TOTAL, 0)),
        B.METRIC_HTTP_4XX: float(status_sum(lambda s: 400 <= s < 500)),
        B.METRIC_HTTP_5XX: float(status_sum(lambda s: 500 <= s < 600)),
        B.METRIC_HTTP_AUTH: float(status_sum(lambda s: s in (401, 403))),
    }


def _db_count(db: Any, stmt: Any, params: dict[str, Any], metric: str) -> float | None:
    try:
        return float(db.execute(stmt, params).scalar() or 0)
    except Exception as exc:  # noqa: BLE001 - one missing source must not stop the rest
        log.warning("gatekeeper.anomaly_source_unavailable", metric=metric, error_type=type(exc).__name__)
        try:
            db.rollback()
        except Exception as rb_exc:  # noqa: BLE001
            log.warning("gatekeeper.anomaly_rollback_failed", error_type=type(rb_exc).__name__)
        return None


def _collect(ctx: RuleContext, start: datetime, end: datetime, needed: set[str]) -> dict[str, float]:
    """Compute only the metrics not yet recorded for this bucket."""
    out: dict[str, float] = {}
    http_names = {B.METRIC_HTTP_TOTAL, B.METRIC_HTTP_4XX, B.METRIC_HTTP_5XX, B.METRIC_HTTP_AUTH}
    if needed & http_names:
        try:
            counts = http_counts(ctx.redis, end - timedelta(minutes=1), 60)
            out.update({k: v for k, v in _http_metrics(counts).items() if k in needed})
        except Exception as exc:  # noqa: BLE001
            log.warning("gatekeeper.anomaly_source_unavailable", metric="http", error_type=type(exc).__name__)
    params = {"start": start, "end": end}
    for metric, stmt, extra in (
        (B.METRIC_NEW_WORKSPACES, _COUNT_WORKSPACES, {}),
        (B.METRIC_NEW_AGENT_IDENTITIES, _COUNT_AGENT_IDENTITIES, {}),
        (B.METRIC_GATEWAY_REQUESTS, _COUNT_GATEWAY, {"sources": list(B.GATEWAY_SOURCES)}),
    ):
        if metric in needed:
            v = _db_count(ctx.db, stmt, {**params, **extra}, metric)
            if v is not None:
                out[metric] = v
    return out


def _severity(score: float, value: float, floor: float) -> str:
    if score >= settings.gatekeeper_anomaly_critical_score and value >= 2 * floor:
        return "critical"
    return "warning"


@rule(SPIKE_RULE, "Platform metric far above its hour-of-week baseline (robust z-score)")
def metric_spike(ctx: RuleContext) -> list[Finding]:
    if ctx.redis is None:
        return []
    end = datetime.fromtimestamp(baseline.bucket_start(ctx.now), tz=timezone.utc)
    start = end - timedelta(seconds=B.BUCKET_SECONDS)
    bucket = int(start.timestamp())
    metrics = list(B.ANOMALY_MIN_VALUE)
    values: dict[str, float] = {}
    needed: set[str] = set()
    for m in metrics:
        v = baseline.recorded_value(ctx.redis, m, bucket)
        if v is None:
            needed.add(m)
        else:
            values[m] = v
    for m, v in _collect(ctx, start, end, needed).items():
        if baseline.record(ctx.redis, m, bucket, v):
            values[m] = v
    threshold = settings.gatekeeper_anomaly_score_threshold
    findings: list[Finding] = []
    for m in metrics:
        if m not in values:
            continue
        a = baseline.assess(ctx.redis, m, values[m], bucket)
        floor = B.ANOMALY_MIN_VALUE[m]
        if a is None or a.cold_start or a.score <= threshold or values[m] < floor:
            continue
        findings.append(Finding(
            rule_id=SPIKE_RULE,
            severity=_severity(a.score, values[m], floor),
            title=f"{m} far above baseline",
            detail=(f"{m} was {values[m]:.0f} in the hour starting {start:%Y-%m-%d %H:00} UTC; "
                    f"expected ~{a.expected:.0f} ({a.method}, {a.samples} samples), "
                    f"robust z {a.score:.1f}."),
            fingerprint=f"{m}:{bucket}",
            evidence={"metric": m, "bucket_start": start.isoformat(), "value": values[m],
                      "expected": round(a.expected, 2), "spread": round(a.spread, 2),
                      "score": round(a.score, 2), "method": a.method, "samples": a.samples,
                      "floor": floor},
        ))
    return findings


@rule(DROP_RULE, "http_total near zero during a normally busy hour (possible outage)")
def traffic_drop(ctx: RuleContext) -> list[Finding]:
    if ctx.redis is None:
        return []
    window = B.DROP_WINDOW_MINUTES
    try:
        counts = http_counts(ctx.redis, ctx.now - timedelta(minutes=1), window)
    except Exception as exc:  # noqa: BLE001
        log.warning("gatekeeper.anomaly_source_unavailable", metric="http", error_type=type(exc).__name__)
        return []
    rate = float(counts.get(C.HTTP_FIELD_TOTAL, 0)) * (60.0 / window)
    a = baseline.assess(ctx.redis, B.METRIC_HTTP_TOTAL, rate, ctx.now)
    if a is None or a.cold_start or a.expected < B.DROP_MIN_EXPECTED_PER_HOUR:
        return []
    if rate > settings.gatekeeper_anomaly_drop_fraction * a.expected:
        return []
    bucket = baseline.bucket_start(ctx.now)
    return [Finding(
        rule_id=DROP_RULE,
        severity="warning",
        title="HTTP traffic dropped to near zero",
        detail=(f"Last {window} min ran at ~{rate:.0f} requests/hour; this hour normally sees "
                f"~{a.expected:.0f} ({a.method}, {a.samples} samples). Possible outage or "
                "broken metrics pipeline."),
        fingerprint=f"http_total:{bucket}",
        evidence={"metric": B.METRIC_HTTP_TOTAL, "window_minutes": window, "rate_per_hour": rate,
                  "expected": round(a.expected, 2), "score": round(a.score, 2),
                  "method": a.method, "samples": a.samples},
    )]
