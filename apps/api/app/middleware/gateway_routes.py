"""Path allowlist for the gateway-only hostname.

Active only when ``GATEWAY_HOST_ROUTE_MODE`` is ``report`` or ``enforce``.
``report`` logs non-allowlisted requests and lets them through; ``enforce``
answers 404. Logs carry method + a coarse path template only: no query string,
headers, body, or identifier-like path segments.
"""
from __future__ import annotations

import os
import re

import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

from app.middleware import gateway_route_constants as C

log = structlog.get_logger(__name__)

_SAFE_SEGMENT = re.compile(r"^\.?[a-z][a-z_.-]*$")


def parse_mode(raw: str | None) -> str:
    value = (raw or C.MODE_OFF).strip().lower()
    if value not in C.VALID_MODES:
        log.warning("gateway.route_mode_invalid", value=value[:16], fallback=C.MODE_OFF)
        return C.MODE_OFF
    return value


def _extra_prefixes() -> tuple[str, ...]:
    raw = os.environ.get(C.ENV_EXTRA_PREFIXES, "")
    return tuple(p.strip().rstrip("/") for p in raw.split(",") if p.strip().startswith("/"))


def is_allowed(path: str, prefixes: tuple[str, ...]) -> bool:
    if not path.startswith("/") or ".." in path.split("/") or "//" in path:
        return False
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def path_template(path: str) -> str:
    """Coarse, non-identifying template: leading literal segments then ``*``."""
    segs = [s for s in path.split("/") if s]
    kept: list[str] = []
    for seg in segs[: C.LOG_TEMPLATE_MAX_SEGMENTS]:
        if len(seg) <= C.LOG_SEGMENT_MAX_LEN and _SAFE_SEGMENT.match(seg):
            kept.append(seg)
        else:
            kept.append("*")
            break
    template = "/" + "/".join(kept)
    if len(segs) > len(kept) and kept[-1] != "*":
        template += "/*"
    return template


class GatewayRouteAllowlistMiddleware:
    """Pure ASGI (no response buffering, safe for SSE/streaming)."""

    def __init__(self, app: ASGIApp, mode: str = C.MODE_REPORT, extra_prefixes: tuple[str, ...] | None = None) -> None:
        self.app = app
        self.mode = mode
        self.prefixes = C.GATEWAY_ALLOWED_PREFIXES + (_extra_prefixes() if extra_prefixes is None else extra_prefixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or self.mode == C.MODE_OFF:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if is_allowed(path, self.prefixes):
            await self.app(scope, receive, send)
            return
        log.info(
            C.LOG_EVENT_NOT_ALLOWLISTED,
            method=scope.get("method", "WS" if scope["type"] == "websocket" else ""),
            path_template=path_template(path),
            mode=self.mode,
        )
        if self.mode != C.MODE_ENFORCE:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await send({"type": "http.response.start", "status": 404,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(C.NOT_FOUND_BODY)).encode())]})
        await send({"type": "http.response.body", "body": C.NOT_FOUND_BODY})
