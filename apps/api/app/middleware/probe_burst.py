"""Probe-burst limiter: detect clients that generate many probing 4xx responses.

Counts 401/403/404/405/410/422 per client IP in Redis (fixed window). Crossing
the threshold logs ``security.probe_burst_detected`` once, sends one platform
Slack alert, and answers 429 to that client for a cool-down period.

Detection control, so it fails open: any Redis error is logged at warning level
and the request proceeds. Logs carry a hashed client key and coarse path
templates only: no raw IP, query string, header or body.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

import structlog
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.middleware import probe_burst_constants as C
from app.middleware.gateway_routes import path_template

log = structlog.get_logger(__name__)

_redis_client: Any = None
_last_redis_warn = 0.0


def _get_redis() -> Any:
    global _redis_client
    if _redis_client is None:
        import redis.asyncio as aioredis
        _redis_client = aioredis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=C.REDIS_SOCKET_TIMEOUT_SECONDS,
            socket_timeout=C.REDIS_SOCKET_TIMEOUT_SECONDS,
        )
    return _redis_client


def is_exempt(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in C.EXEMPT_PREFIXES)


def client_key(request: Request) -> str | None:
    """Hashed client key from the shared audit client-IP derivation, or None.

    None (never counted, never blocked) when no safe IP exists. With no trusted
    proxy configured but proxy headers present, the TCP peer is the proxy, and a
    shared key would let one prober block every user, so we skip.
    """
    from app.modules.guard.routers.events_common import _client_ip_from, _trusted_cidrs
    trusted = _trusted_cidrs()
    if not trusted and (request.headers.get("x-forwarded-for") or request.headers.get("cf-connecting-ip")):
        return _platform_proxy_key(request)
    ip = _client_ip_from(request)
    if not ip:
        return None
    peer = request.client.host if request.client else None
    if trusted and ip == peer:  # every hop was a trusted proxy: no real client address
        return None
    return hashlib.sha256(ip.encode()).hexdigest()[: C.CLIENT_KEY_HEX_LEN]


def _platform_proxy_key(request: Request) -> str | None:
    """Key from the Nth X-Forwarded-For hop from the right (PROBE_LIMITER_XFF_HOPS).

    Platform proxies such as Render keep client-sent X-Forwarded-For entries and
    append the address they saw, so only right-hand hops are trustworthy. The
    TCP peer cannot be used: uvicorn --proxy-headers has already rewritten it.
    """
    from app.modules.guard.routers.events_common import _xff_hops
    n = settings.probe_limiter_xff_hops
    hops = _xff_hops(request) if n > 0 else []
    ip = _hop_ip(hops[-n]) if len(hops) >= n > 0 else None
    if ip is None:
        _note_no_ip(request, hops, n)
        return None
    return hashlib.sha256(str(ip).encode()).hexdigest()[: C.CLIENT_KEY_HEX_LEN]


def _hop_ip(hop: str) -> Any:
    """Parse one X-Forwarded-For hop, tolerating ``ip:port`` and ``[v6]:port``."""
    from app.modules.guard.routers.events_common import _parse_ip
    ip = _parse_ip(hop)
    if ip is None and hop.startswith("[") and "]" in hop:
        ip = _parse_ip(hop[1:hop.index("]")])
    if ip is None and hop.count(":") == 1:
        ip = _parse_ip(hop.split(":", 1)[0])
    return ip


def _hop_shape(hop: str | None) -> str:
    if not hop:
        return "none"
    ip = _hop_ip(hop)
    return "unparseable" if ip is None else f"ipv{ip.version}"


_last_no_ip_note = 0.0


def _note_no_ip(request: Request, hops: list[str], n: int) -> None:
    """Throttled shape-only diagnostic: header names, hop count, hop kinds. No values."""
    global _last_no_ip_note
    now = time.monotonic()
    if now - _last_no_ip_note < C.REDIS_WARN_INTERVAL_SECONDS:
        return
    _last_no_ip_note = now
    log.info(C.LOG_EVENT_NO_IP, xff_hops_setting=n, hop_count=len(hops),
             hop_shapes=[_hop_shape(h) for h in hops[-C.DIAG_HOPS_MAX:]],
             headers_present=[h for h in C.DIAG_IP_HEADERS if request.headers.get(h)])


def _warn_redis(op: str, exc: Exception) -> None:
    global _last_redis_warn
    now = time.monotonic()
    if now - _last_redis_warn >= C.REDIS_WARN_INTERVAL_SECONDS:
        _last_redis_warn = now
        log.warning(C.LOG_EVENT_REDIS_DOWN, op=op, error_type=type(exc).__name__)


def _key(*parts: object) -> str:
    return ":".join([C.REDIS_KEY_PREFIX, *map(str, parts)])


def _decode(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


class ProbeBurstLimiterMiddleware:
    """Pure ASGI; no response buffering."""

    def __init__(self, app: ASGIApp, redis_factory: Any = None) -> None:
        self.app = app
        self._redis_factory = redis_factory or _get_redis

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not settings.probe_limiter_enabled or is_exempt(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        try:
            key = client_key(Request(scope))
        except Exception as exc:  # noqa: BLE001 - detection must never break requests
            _warn_redis("client_key", exc)
            key = None
        if key is None:
            await self.app(scope, receive, send)
            return

        retry_after = await self._blocked_ttl(key)
        if retry_after > 0:
            await send({"type": "http.response.start", "status": 429, "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(C.BLOCKED_BODY)).encode()),
                (b"retry-after", str(retry_after).encode())]})
            await send({"type": "http.response.body", "body": C.BLOCKED_BODY})
            return

        status = 0

        async def _send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, _send)
        if status in C.COUNTED_STATUSES:
            await self._record(key, status, path_template(scope.get("path", "")))

    async def _blocked_ttl(self, key: str) -> int:
        try:
            ttl = await self._redis_factory().ttl(_key("blocked", key))
            return int(ttl) if ttl and int(ttl) > 0 else 0
        except Exception as exc:  # noqa: BLE001
            _warn_redis("ttl", exc)
            return 0

    async def _record(self, key: str, status: int, template: str) -> None:
        window = max(1, settings.probe_limiter_window_seconds)
        bucket = int(time.time() // window)
        count_k, paths_k, status_k = (_key(n, key, bucket) for n in ("count", "paths", "status"))
        try:
            r = self._redis_factory()
            pipe = r.pipeline(transaction=False)
            pipe.incr(count_k)
            pipe.expire(count_k, window * 2)
            pipe.hincrby(status_k, str(status), 1)
            pipe.expire(status_k, window * 2)
            pipe.scard(paths_k)
            count, _, _, _, tracked = await pipe.execute()
            if tracked < C.PATH_SET_MAX:
                await r.sadd(paths_k, template)
                await r.expire(paths_k, window * 2)
            if int(count) < settings.probe_limiter_threshold:
                return
            cooldown = max(1, settings.probe_limiter_cooldown_seconds)
            if not await r.set(_key("blocked", key), "1", nx=True, ex=cooldown):
                return  # already blocked; detection was reported for this cool-down
            paths = sorted(_decode(p) for p in await r.smembers(paths_k))
            mix = {_decode(k): int(v) for k, v in (await r.hgetall(status_k)).items()}
            await self._report(r, key, int(count), paths[: C.PATH_SAMPLE_MAX], mix, window, cooldown)
        except Exception as exc:  # noqa: BLE001
            _warn_redis("record", exc)

    async def _report(self, r: Any, key: str, count: int, paths: list[str],
                      mix: dict[str, int], window: int, cooldown: int) -> None:
        log.warning(C.LOG_EVENT_DETECTED, client_key=key, count=count, window_seconds=window,
                    cooldown_seconds=cooldown, sample_paths=paths, status_mix=mix)
        alert_ttl = max(1, settings.probe_limiter_alert_cooldown_seconds)
        if not await r.set(_key("alerted", key), "1", nx=True, ex=alert_ttl):
            return
        text = (f":warning: Probe burst: client `{key}` made {count} probing 4xx requests in "
                f"{window}s and is blocked for {cooldown}s. Statuses {mix}. Paths: {', '.join(paths)}")
        try:
            from app.modules.guard.observability.platform_slack import post_platform_alert
            await asyncio.to_thread(post_platform_alert, surface=C.ALERT_SURFACE, text=text)
        except Exception as exc:  # noqa: BLE001
            log.warning(C.LOG_EVENT_ALERT_FAILED, error_type=type(exc).__name__)
