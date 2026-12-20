"""Probe-burst 4xx limiter: threshold, cool-down, exemptions, fail-open, redaction, alert dedupe."""
import asyncio

import fakeredis
import httpx
import pytest
import structlog
from fastapi import FastAPI

from app.core.config import settings
from app.middleware import probe_burst
from app.middleware.probe_burst import ProbeBurstLimiterMiddleware

CANARY = "sk" + "-canary-" + "ABC123"


@pytest.fixture
def redis_srv():
    server = fakeredis.FakeServer()
    return lambda: fakeredis.FakeAsyncRedis(server=server)


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_enabled", True)
    monkeypatch.setattr(settings, "probe_limiter_threshold", 5)
    monkeypatch.setattr(settings, "probe_limiter_window_seconds", 300)
    monkeypatch.setattr(settings, "probe_limiter_cooldown_seconds", 900)
    monkeypatch.setattr(settings, "probe_limiter_alert_cooldown_seconds", 900)
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "")
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 0)
    probe_burst._last_redis_warn = 0.0


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    import app.modules.guard.observability.platform_slack as ps
    monkeypatch.setattr(ps, "post_platform_alert", lambda **kw: sent.append(kw) or True)
    return sent


def _client(factory):
    app = FastAPI()

    @app.api_route("/{p:path}", methods=["GET", "POST"])
    async def _any(p: str):
        from fastapi import HTTPException
        if p.startswith("gateway/blocked"):
            raise HTTPException(403, "policy")
        raise HTTPException(404, "nope")

    app.add_middleware(ProbeBurstLimiterMiddleware, redis_factory=factory)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 5000)),
                             base_url="http://t")


async def _hit(c, n, path="/oauth/x"):
    return [(await c.get(f"{path}{i}")).status_code for i in range(n)]


@pytest.mark.asyncio
async def test_threshold_triggers_429(redis_srv, alerts):
    async with _client(redis_srv) as c:
        codes = await _hit(c, 5)
        assert set(codes) == {404}
        r = await c.get("/anything")
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


@pytest.mark.asyncio
async def test_cooldown_expiry(redis_srv, alerts, monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_cooldown_seconds", 1)
    async with _client(redis_srv) as c:
        await _hit(c, 5)
        assert (await c.get("/a")).status_code == 429
        await asyncio.sleep(1.2)
        assert (await c.get("/a")).status_code == 404


@pytest.mark.asyncio
async def test_exempt_paths_never_count(redis_srv, alerts):
    async with _client(redis_srv) as c:
        assert set(await _hit(c, 20, "/gateway/blocked")) == {403}
        assert set(await _hit(c, 20, "/health/x")) == {404}
        assert (await c.get("/other")).status_code == 404  # still not blocked


@pytest.mark.asyncio
async def test_redis_down_fails_open(alerts, monkeypatch):
    class Boom:
        def __getattr__(self, name):
            raise ConnectionError("redis down")
    async with _client(lambda: Boom()) as c:
        with structlog.testing.capture_logs() as logs:
            assert set(await _hit(c, 12)) == {404}
    assert any(e["event"] == "security.probe_burst_redis_unavailable" and e["log_level"] == "warning" for e in logs)


@pytest.mark.asyncio
async def test_log_redacted_and_single_alert(redis_srv, alerts):
    async with _client(redis_srv) as c:
        with structlog.testing.capture_logs() as logs:
            for i in range(5):
                await c.get(f"/share/{CANARY}{i}?token={CANARY}")
            for _ in range(5):
                await c.get("/after")  # blocked, must not re-alert
    det = [e for e in logs if e["event"] == "security.probe_burst_detected"]
    assert len(det) == 1 and det[0]["count"] == 5 and det[0]["status_mix"] == {"404": 5}
    blob = repr(det) + repr(alerts)
    assert CANARY not in blob and "token=" not in blob and "203.0.113.9" not in blob
    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_proxy_headers_without_trusted_cidrs_skipped(redis_srv, alerts):
    async with _client(redis_srv) as c:
        for i in range(10):
            r = await c.get(f"/x{i}", headers={"x-forwarded-for": "198.51.100.1"})
            assert r.status_code == 404


@pytest.mark.asyncio
async def test_platform_proxy_rightmost_hop_counts(redis_srv, alerts, monkeypatch):
    """Render-style: client-sent entries kept, proxy appends the real address."""
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 1)
    async with _client(redis_srv) as c:
        for i in range(5):  # attacker rotates the forgeable left-hand entry
            h = {"x-forwarded-for": f"10.9.9.{i}, 198.51.100.7"}
            assert (await c.get(f"/x{i}", headers=h)).status_code == 404
        assert (await c.get("/y", headers={"x-forwarded-for": "1.2.3.4, 198.51.100.7"})).status_code == 429
        # A different real client behind the same proxy is unaffected.
        assert (await c.get("/y", headers={"x-forwarded-for": "198.51.100.8"})).status_code == 404


@pytest.mark.asyncio
async def test_platform_proxy_cannot_frame_another_client(redis_srv, alerts, monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 1)
    async with _client(redis_srv) as c:
        for i in range(5):  # forged victim address on the left, attacker on the right
            await c.get(f"/x{i}", headers={"x-forwarded-for": "198.51.100.8, 198.51.100.7"})
        assert (await c.get("/z", headers={"x-forwarded-for": "198.51.100.8"})).status_code == 404


@pytest.mark.asyncio
async def test_platform_proxy_bad_or_short_header_skipped(redis_srv, alerts, monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    async with _client(redis_srv) as c:
        for i in range(8):
            assert (await c.get(f"/x{i}", headers={"x-forwarded-for": "198.51.100.7"})).status_code == 404
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 1)
    async with _client(redis_srv) as c:
        for i in range(8):
            assert (await c.get(f"/x{i}", headers={"x-forwarded-for": "not-an-ip"})).status_code == 404


@pytest.mark.asyncio
async def test_platform_proxy_hop_with_port_counts(redis_srv, alerts, monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 1)
    async with _client(redis_srv) as c:
        for i in range(5):
            await c.get(f"/x{i}", headers={"x-forwarded-for": "198.51.100.7:51234"})
        assert (await c.get("/y", headers={"x-forwarded-for": "[2001:db8::7]:443"})).status_code == 404
        assert (await c.get("/y", headers={"x-forwarded-for": "198.51.100.7:1"})).status_code == 429


@pytest.mark.asyncio
async def test_no_ip_diagnostic_has_shapes_not_values(redis_srv, alerts, monkeypatch):
    monkeypatch.setattr(settings, "probe_limiter_xff_hops", 2)
    probe_burst._last_no_ip_note = 0.0
    async with _client(redis_srv) as c:
        with structlog.testing.capture_logs() as logs:
            await c.get("/x", headers={"x-forwarded-for": "198.51.100.7", "cf-connecting-ip": "198.51.100.7"})
    diag = [e for e in logs if e["event"] == "security.probe_burst_no_safe_client_ip"]
    assert len(diag) == 1 and diag[0]["hop_shapes"] == ["ipv4"] and diag[0]["hop_count"] == 1
    assert diag[0]["headers_present"] == ["x-forwarded-for", "cf-connecting-ip"]
    assert "198.51.100.7" not in repr(diag)
