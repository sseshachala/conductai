"""Per-minute HTTP counters in Redis for gatekeeper detectors.

Pure ASGI, never buffers bodies. Counts every non-exempt request into
``gatekeeper:http:<epoch_minute>`` (fields in modules/gatekeeper/constants.py);
4xx/5xx also by status and by method + route template. No IPs, query strings,
headers or bodies. Fails open: Redis errors are logged (throttled) and ignored.
"""
from __future__ import annotations

import time
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.middleware.gateway_routes import path_template
from app.modules.gatekeeper import constants as C

log = structlog.get_logger(__name__)
_client: Any = None
_last_warn = 0.0


def _get_redis() -> Any:
    global _client
    if _client is None:
        import redis.asyncio as aioredis
        _client = aioredis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.25, socket_timeout=0.25)
    return _client


class RequestMetricsMiddleware:
    def __init__(self, app: ASGIApp, redis_factory: Any = None) -> None:
        self.app = app
        self._redis_factory = redis_factory or _get_redis

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not settings.gatekeeper_enabled or path in C.HTTP_EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        status = 0

        async def _send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            await self._record(scope.get("method", ""), path, status or 500)

    async def _record(self, method: str, path: str, status: int) -> None:
        global _last_warn
        key = f"{C.REDIS_HTTP_PREFIX}:{int(time.time() // 60)}"
        try:
            pipe = self._redis_factory().pipeline(transaction=False)
            pipe.hincrby(key, C.HTTP_FIELD_TOTAL, 1)
            if status >= 400:
                pipe.hincrby(key, f"{C.HTTP_FIELD_STATUS}{status}", 1)
                pipe.hincrby(key, f"{C.HTTP_FIELD_PATH}{method} {path_template(path)}:{status}", 1)
            pipe.expire(key, C.HTTP_COUNTER_TTL_SECONDS)
            await pipe.execute()
        except Exception as exc:  # noqa: BLE001 - metrics must never break requests
            now = time.monotonic()
            if now - _last_warn >= C.REDIS_WARN_INTERVAL_SECONDS:
                _last_warn = now
                log.warning("gatekeeper.metrics_redis_unavailable", error_type=type(exc).__name__)
