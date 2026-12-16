"""Streaming guard for gateway responses (#2685).

Wraps an upstream byte iterator with first-byte / idle / total timeouts and
Responses-API terminal-event semantics:

* A failed stream (timeout, upstream error, truncation) ends with an explicit
  ``response.failed`` SSE frame -- never a fabricated ``response.completed``.
* Client cancellation is NOT converted into a frame: it propagates so callers
  run their cleanup, and the upstream iterator is closed in ``finally``.
* Nothing here retries; once bytes reached the client a retry could duplicate
  or corrupt output.

Logging is structured and carries ids and counters only, never payloads."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import AsyncIterator

import structlog

from app.modules.guard import gateway_stream_constants as C

log = structlog.get_logger("app.modules.guard.gateway_stream_guard")


@dataclass(frozen=True)
class StreamTimeouts:
    first_byte: float | None
    idle: float | None
    total: float | None


def resolve_timeouts(total: float | None) -> StreamTimeouts:
    """Profile ``timeout_seconds`` is the total; first-byte/idle come from settings."""
    try:
        from app.core.config import settings
        fb = float(settings.gateway_stream_first_byte_timeout_seconds)
        idle = float(settings.gateway_stream_idle_timeout_seconds)
    except Exception:
        fb, idle = C.DEFAULT_FIRST_BYTE_TIMEOUT_SECONDS, C.DEFAULT_IDLE_TIMEOUT_SECONDS
    return StreamTimeouts(
        first_byte=fb if fb > 0 else None,
        idle=idle if idle > 0 else None,
        total=total,
    )


def stream_total_seconds(profile_timeout: float | None) -> float | None:
    """Wall-clock cap for a stream body.

    The profile's ``timeout_seconds`` bounds the wait for a response to
    start. A streaming reply that keeps producing bytes can legitimately run
    far longer (a coding agent writing a large file), so the body cap never
    drops below ``STREAM_TOTAL_TIMEOUT_FLOOR_SECONDS``. First-byte and idle
    timeouts still catch stalls.
    """
    if profile_timeout is None:
        return None
    return max(float(profile_timeout), C.STREAM_TOTAL_TIMEOUT_FLOOR_SECONDS)


@dataclass
class StreamState:
    """Outcome record the owning wrapper reads after the stream ends."""
    failure_code: str | None = None
    failure_message: str | None = None
    terminal_seen: bool = False
    bytes_sent: int = 0
    error: BaseException | None = None
    _tail: bytes = field(default=b"", repr=False)

    @property
    def failed(self) -> bool:
        return self.failure_code is not None


def is_responses_path(path: str | None) -> bool:
    p = (path or "").split("?", 1)[0].rstrip("/")
    return p.endswith(C.RESPONSES_PATH_SUFFIXES)


def stream_protocol(path: str | None) -> str | None:
    """Terminal-frame protocol for a request path; None keeps abort semantics."""
    p = (path or "").split("?", 1)[0].rstrip("/")
    if p.endswith(C.RESPONSES_PATH_SUFFIXES):
        return C.PROTOCOL_RESPONSES
    if p.endswith(C.ANTHROPIC_PATH_SUFFIXES):
        return C.PROTOCOL_ANTHROPIC
    if p.endswith(C.CHAT_PATH_SUFFIXES):
        return C.PROTOCOL_CHAT
    return None


def _chat_line_terminal(line: bytes) -> bool:
    if line == b"data: [DONE]" or line == b"data:[DONE]":
        return True
    if not line.startswith(b"data:"):
        return False
    if b'"error"' not in line and b"finish_reason" not in line:
        return False
    try:
        obj = json.loads(line[5:])
    except Exception:
        return False
    if not isinstance(obj, dict):
        return False
    if obj.get("error"):
        return True
    return any(isinstance(c, dict) and c.get("finish_reason") for c in obj.get("choices") or [])


def _scan_terminal(state: StreamState, chunk: bytes, protocol: str = C.PROTOCOL_RESPONSES) -> None:
    """Detect terminal SSE events across chunk boundaries (line oriented)."""
    buf = state._tail + chunk
    lines = buf.split(b"\n")
    state._tail = lines.pop()[-4096:]  # keep the unterminated remainder, bounded
    for raw in lines:
        line = raw.strip()
        if protocol == C.PROTOCOL_CHAT:
            if _chat_line_terminal(line):
                state.terminal_seen = True
            continue
        terminal = (
            C.ANTHROPIC_TERMINAL_EVENTS if protocol == C.PROTOCOL_ANTHROPIC
            else C.RESPONSES_TERMINAL_EVENTS
        )
        if line.startswith(b"event:"):
            name = line[6:].strip().decode("utf-8", "ignore")
        elif line.startswith(b"data:") and b'"type"' in line:
            try:
                name = str(json.loads(line[5:]).get("type", ""))
            except Exception:
                continue
        else:
            continue
        if name in terminal:
            state.terminal_seen = True


def build_failure_frame(code: str, message: str, *, request_id: str | None = None) -> bytes:
    """``response.failed`` SSE frame per the OpenAI Responses stream contract."""
    payload = {
        "type": "response.failed",
        "response": {
            "id": f"resp_conduct_{request_id}" if request_id else "resp_conduct_failed",
            "object": "response",
            "status": "failed",
            "error": {"code": code, "message": message},
        },
    }
    return f"event: response.failed\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


def build_anthropic_failure_frame(code: str, message: str) -> bytes:
    """Anthropic SSE ``error`` event. Never followed by ``message_stop``."""
    payload = {"type": "error", "error": {"type": C.ANTHROPIC_ERROR_TYPE, "message": f"[{code}] {message}"}}
    return f"event: error\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


def build_chat_failure_frame(code: str, message: str) -> bytes:
    """OpenAI-compatible final error chunk. No ``[DONE]``, no finish_reason."""
    payload = {"error": {"message": message, "type": code, "code": code}}
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


def build_protocol_failure_frame(protocol: str, code: str, message: str, request_id: str | None) -> bytes:
    if protocol == C.PROTOCOL_ANTHROPIC:
        return build_anthropic_failure_frame(code, message)
    if protocol == C.PROTOCOL_CHAT:
        return build_chat_failure_frame(code, message)
    return build_failure_frame(code, message, request_id=request_id)


async def guarded_stream(
    original,
    *,
    timeouts: StreamTimeouts,
    started_monotonic: float,
    state: StreamState,
    protocol: str | None,
    request_id: str | None = None,
    log_ctx: dict | None = None,
) -> AsyncIterator[bytes]:
    """Yield chunks from ``original``; on failure emit a terminal error frame and stop.

    The caller reads ``state`` for the outcome (``failure_code``, ``error``).
    CancelledError / GeneratorExit propagate untouched.
    """
    ctx = {"request_id": request_id, **(log_ctx or {})}
    iterator = original.__aiter__() if hasattr(original, "__aiter__") else original
    first = True
    failure: tuple[str, BaseException | None] | None = None
    try:
        while True:
            budget = None
            if timeouts.total is not None:
                budget = timeouts.total - (time.monotonic() - started_monotonic)
                if budget <= 0:
                    failure = (C.FAILURE_TOTAL_TIMEOUT, None)
                    break
            silence = timeouts.first_byte if first else timeouts.idle
            wait, code = silence, (C.FAILURE_FIRST_BYTE_TIMEOUT if first else C.FAILURE_IDLE_TIMEOUT)
            if budget is not None and (wait is None or budget < wait):
                wait, code = budget, C.FAILURE_TOTAL_TIMEOUT
            try:
                chunk = await (
                    iterator.__anext__() if wait is None
                    else asyncio.wait_for(iterator.__anext__(), timeout=wait)
                )
            except StopAsyncIteration:
                break
            except asyncio.TimeoutError as exc:
                failure = (code, exc)
                break
            except (asyncio.CancelledError, GeneratorExit):
                raise
            except Exception as exc:  # noqa: BLE001 - upstream transport/protocol error
                failure = (C.FAILURE_UPSTREAM_ERROR, exc)
                break
            data = chunk.encode("utf-8") if isinstance(chunk, str) else chunk
            first = False
            state.bytes_sent += len(data)
            if protocol:
                _scan_terminal(state, data, protocol)
            yield data
        if failure is None and protocol and not state.terminal_seen:
            failure = (C.FAILURE_TRUNCATED, None)
    finally:
        # Always stop the upstream request, including on client disconnect.
        close = getattr(original, "aclose", None)
        if close is not None:
            from anyio import CancelScope
            with CancelScope(shield=True):
                try:
                    await close()
                except Exception:
                    log.warning("gateway.stream.upstream_close_failed", **ctx)

    if failure is not None:
        code, exc = failure
        state.failure_code = code
        state.failure_message = C.FAILURE_MESSAGES[code]
        state.error = exc if exc is not None else (
            asyncio.TimeoutError(state.failure_message) if code.endswith("timeout")
            else RuntimeError(state.failure_message)
        )
        log.warning(
            "gateway.stream.failed", failure=code, bytes_sent=state.bytes_sent,
            error_type=type(exc).__name__ if exc is not None else None,
            elapsed_ms=int((time.monotonic() - started_monotonic) * 1000), **ctx,
        )
        if protocol:
            yield build_protocol_failure_frame(protocol, code, state.failure_message, request_id)


def _first_header(headers, names) -> str | None:
    for name in names:
        value = headers.get(name)
        if value:
            value = str(value).strip()[: C.MAX_CORRELATION_ID_LEN]
            # Opaque ids only: printable, no whitespace/control characters.
            if value.isprintable() and not any(ch.isspace() for ch in value):
                return value
    return None


def extract_ingress_request_id(headers) -> str | None:
    """Request id stamped by the ingress/proxy or the client (sanitized)."""
    return _first_header(headers, C.INGRESS_REQUEST_ID_HEADERS)


def extract_upstream_request_id(headers) -> str | None:
    """Provider-side request id from upstream response headers (sanitized)."""
    return _first_header(headers, C.UPSTREAM_REQUEST_ID_HEADERS)
