"""Caller IP that a client cannot forge through X-Forwarded-For.

Render (behind Cloudflare) keeps client-sent X-Forwarded-For entries and
appends the hops it saw, and uvicorn --forwarded-allow-ips=* copies the
LEFTMOST entry into request.client.host. Both are client-controlled. Only the
Nth hop from the right is trustworthy, where N = PROBE_LIMITER_XFF_HOPS (the
number of proxies we run behind; 2 in production). Used when
TRUSTED_PROXY_CIDRS is not configured.
"""
from __future__ import annotations

import ipaddress

from starlette.requests import HTTPConnection

from app.core.config import settings


def _parse(hop: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    hop = hop.strip()
    if hop.startswith("[") and "]" in hop:
        hop = hop[1:hop.index("]")]
    elif hop.count(":") == 1:
        hop = hop.split(":", 1)[0]
    try:
        return ipaddress.ip_address(hop)
    except ValueError:
        return None


def hop_client_ip(request: HTTPConnection) -> str | None:
    """The Nth X-Forwarded-For hop from the right, or None if not configured/parseable."""
    n = int(getattr(settings, "probe_limiter_xff_hops", 0) or 0)
    if n <= 0:
        return None
    xff = request.headers.get("x-forwarded-for") or ""
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    if len(hops) < n:
        return None
    ip = _parse(hops[-n])
    return str(ip) if ip is not None else None


def peer_ip(request: HTTPConnection) -> str | None:
    """Untrusted-proxy fallback: right-hand hop when configured, else the TCP peer."""
    return hop_client_ip(request) or (request.client.host if request.client else None)
