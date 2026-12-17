"""Bounded-retry JSON requests. Errors carry fixed codes, never URLs, tokens or response text."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from .constants import (
    BACKOFF_BASE_SECONDS,
    BACKOFF_CAP_SECONDS,
    MAX_ATTEMPTS,
    REQUEST_TIMEOUT_SECONDS,
    RETRYABLE_STATUSES,
)


class SyncError(Exception):
    def __init__(self, code: str, status: int | None = None, attempts: int = 1):
        super().__init__(code)
        self.code = code
        self.status = status
        self.attempts = attempts


def _classify(status: int) -> str:
    if status in (401, 403):
        return "not_authorized"
    if status == 404:
        return "endpoint_unavailable"
    if status == 422:
        return "rejected_payload"
    return "server_error" if status >= 500 else "request_rejected"


def request(
    method: str,
    url: str,
    token: str,
    body: dict | None = None,
    *,
    opener: Callable = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
    last = SyncError("offline")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with opener(urllib.request.Request(url, data=data, headers=headers, method=method),
                        timeout=REQUEST_TIMEOUT_SECONDS) as response:
                raw = response.read()
            try:
                result = json.loads(raw) if raw else {}
            except ValueError:
                result = {}
            return result if isinstance(result, dict) else {}
        except urllib.error.HTTPError as error:
            last = SyncError(_classify(error.code), error.code, attempt)
            if error.code not in RETRYABLE_STATUSES:
                raise last from None
        except (urllib.error.URLError, TimeoutError, OSError):
            last = SyncError("offline", None, attempt)
        if attempt < MAX_ATTEMPTS:
            sleep(min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1)))
    raise last
