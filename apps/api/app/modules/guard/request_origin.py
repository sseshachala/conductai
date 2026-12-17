"""Request origin (where an audit event came from): untrusted header parsing.

Every value here is client-controlled. It is capped and stripped of control
characters before it is stored, and it is never used for authorization.
``client_ip`` comes from the transport (``_client_ip_from``), not a header the
caller can set freely. None of these fields is part of the audit hash chain
except ``hostname`` / ``os_info``, which hash v3 already covered (see
``audit_chain``); the other three are outside it.
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, replace
from typing import Mapping

from app.modules.guard import request_origin_constants as C


def clean(value: object, limit: int) -> str | None:
    """Strip control chars, trim, cap. Empty becomes None."""
    if value is None:
        return None
    text = C.CONTROL_CHARS.sub("", str(value)).strip()
    return text[:limit] or None


def parse_user_agent(user_agent: str | None) -> tuple[str, str | None]:
    """Map a User-Agent to (ai_tool, client_version); ("unknown", None) on no match."""
    ua = clean(user_agent, C.MAX_USER_AGENT)
    if not ua:
        return C.UNKNOWN_TOOL, None
    for pattern, tool in C.UA_PATTERNS:
        match = pattern.search(ua)
        if match:
            return tool, clean(match.group("v"), C.MAX_CLIENT_VERSION)
    return C.UNKNOWN_TOOL, None


@dataclass(frozen=True)
class RequestOrigin:
    session_id: str | None = None
    hostname: str | None = None
    os_info: str | None = None
    device_id: str | None = None
    client_version: str | None = None
    client_ip: str | None = None
    ai_tool: str | None = None  # from the User-Agent; None when unrecognised

    def without_ip(self) -> "RequestOrigin":
        return replace(self, client_ip=None)


def origin_from_headers(headers: Mapping[str, str], client_ip: str | None = None) -> RequestOrigin:
    """Build an origin from gateway request headers (case-insensitive mapping)."""
    session_id = None
    for name in C.SESSION_HEADERS:
        session_id = clean(headers.get(name), C.MAX_SESSION_ID)
        if session_id:
            break
    tool, version = parse_user_agent(headers.get(C.HDR_USER_AGENT))
    return RequestOrigin(
        session_id=session_id,
        hostname=clean(headers.get(C.HDR_HOSTNAME), C.MAX_HOSTNAME),
        os_info=clean(headers.get(C.HDR_OS), C.MAX_OS),
        device_id=clean(headers.get(C.HDR_DEVICE_ID), C.MAX_DEVICE_ID),
        client_version=version,
        client_ip=clean(client_ip, C.MAX_CLIENT_IP),
        ai_tool=None if tool == C.UNKNOWN_TOOL else tool,
    )


# Set at gateway ingress; read by the audit writers (they run as background tasks
# in the request's context). Writers also accept an explicit ``origin=``.
_current: contextvars.ContextVar[RequestOrigin | None] = contextvars.ContextVar(
    "guard_request_origin", default=None)


def set_current_origin(origin: RequestOrigin | None) -> None:
    _current.set(origin)


def current_origin() -> RequestOrigin:
    return _current.get() or RequestOrigin()
