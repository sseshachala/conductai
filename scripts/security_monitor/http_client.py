"""Minimal stdlib HTTP + TLS helpers. Bodies are drained, never returned or logged."""
from __future__ import annotations

import contextlib
import json
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

from constants import (
    HTTP_TIMEOUT_SECONDS,
    MAX_BODY_READ_BYTES,
    TLS_TIMEOUT_SECONDS,
    USER_AGENT,
)


@dataclass(frozen=True)
class Response:
    status: int | None
    headers: dict[str, str] = field(default_factory=dict)
    error: str | None = None  # short error class name, never a body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # surface 3xx as-is: a redirect is not a 404


_OPENER = urllib.request.build_opener(_NoRedirect)


def request(
    method: str,
    url: str,
    *,
    json_body: object | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> Response:
    data = None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if json_body is not None:
        data = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            resp.read(MAX_BODY_READ_BYTES)
            return Response(resp.status, _lower(resp.headers))
    except urllib.error.HTTPError as exc:
        with contextlib.suppress(Exception):
            exc.read(MAX_BODY_READ_BYTES)
        return Response(exc.code, _lower(exc.headers))
    except (TimeoutError, urllib.error.URLError, ssl.SSLError, OSError) as exc:
        return Response(None, {}, type(exc).__name__)


def get_json(url: str, headers: dict[str, str], timeout: float = HTTP_TIMEOUT_SECONDS):
    """GET a JSON document (GitHub API). Returns (status, parsed, link_header)."""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"null"), resp.headers.get("Link", "")
    except urllib.error.HTTPError as exc:
        return exc.code, None, ""
    except (TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
        return None, type(exc).__name__, ""


def tls_days_remaining(host: str, port: int = 443, timeout: float = TLS_TIMEOUT_SECONDS) -> float:
    """Days until the leaf certificate's notAfter. Raises on handshake failure."""
    ctx = ssl.create_default_context()
    with (socket.create_connection((host, port), timeout=timeout) as sock,
          ctx.wrap_socket(sock, server_hostname=host) as tls):
        cert = tls.getpeercert()
    expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), tz=timezone.utc)
    return (expires - datetime.now(timezone.utc)).total_seconds() / 86400.0


def _lower(headers) -> dict[str, str]:
    return {k.lower(): v for k, v in (headers or {}).items()}
