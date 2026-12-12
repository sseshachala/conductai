"""#2685 -- Responses streaming reliability: timeouts, terminal-event
semantics, cancellation cleanup and correlation ids.

Deterministic and bounded: fake async upstream streams, sub-second timeouts,
no network. Every failure case asserts ``response.completed`` is never
fabricated and that audit/budget cleanup runs exactly once."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.responses import StreamingResponse

from app.modules.guard import gateway_stream_constants as C
from app.modules.guard.gateway_stream_guard import (
    StreamState,
    build_failure_frame,
    extract_ingress_request_id,
    extract_upstream_request_id,
    guarded_stream,
    resolve_timeouts,
    StreamTimeouts,
)

RESPONSES = "/gateway/v1/openai/v1/responses"
CHAT = "/gateway/v1/openai/v1/chat/completions"
CREATED = b'event: response.created\ndata: {"type":"response.created"}\n\n'
DELTA = b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"x"}\n\n'
COMPLETED = b'event: response.completed\ndata: {"type":"response.completed"}\n\n'

pytestmark = pytest.mark.anyio("asyncio")


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Probe:
    """Records cleanup side effects so tests can assert exactly-once."""

    def __init__(self):
        self.finalize: list[dict] = []
        self.closed = 0
        self.settled = 0
        self.upstream_closed = 0


@pytest.fixture
def probe(monkeypatch):
    p = Probe()

    async def _fin(**kw):
        p.finalize.append(kw)

    async def _close(_d):
        p.closed += 1

    monkeypatch.setattr("app.modules.guard.gateway_lifecycle.finalize_durable_row", _fin)
    monkeypatch.setattr("app.modules.guard.gateway_lifecycle.close_durable_row", _close)
    monkeypatch.setattr(
        "app.runtime.accounting.shadow_writer.write_receipts_for_attempts",
        lambda **kw: ["receipt-1"],
    )

    def _settle(**kw):
        p.settled += 1

    monkeypatch.setattr("app.modules.guard.gateway_lifecycle.settle_reservations", _settle)
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock())
    return p


@pytest.fixture
def fast_timeouts(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "gateway_stream_first_byte_timeout_seconds", 0.15)
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 0.15)


def _upstream(steps, probe=None):
    """steps: bytes | float (sleep) | Exception (raised)."""
    async def gen():
        try:
            for step in steps:
                if isinstance(step, Exception):
                    raise step
                if isinstance(step, float):
                    await asyncio.sleep(step)
                else:
                    yield step
        finally:
            if probe is not None:
                probe.upstream_closed += 1
    return gen()


def _wrap(probe, steps, *, operation=RESPONSES, deadline=5.0):
    from app.modules.guard.gateway_v2_stream import _wrap_v2_stream_finalize
    import time
    inner = StreamingResponse(_upstream(steps, probe), media_type="text/event-stream")
    return _wrap_v2_stream_finalize(
        inner,
        durable=None, row_id="row-1", workspace_id="ws", provider="openai", model="gpt",
        operation=operation, body={}, ingress_decision="allowed", ingress_rule_id=None,
        routing_meta={"billable": True}, clerk_user_id=None, ai_tool=None, user_email=None,
        started_monotonic=time.monotonic(), stream_deadline_seconds=deadline,
        reservations=[MagicMock(estimated_micros=10)],
        _routing_meta={"billable": True},
        upstream_capture=bytearray(b'data: {"usage":{}}\n'),
        upstream_request_id="req_up_1", ingress_request_id="ing-1",
    )


async def _drain(resp):
    out = b""
    async for chunk in resp.body_iterator:
        out += chunk
    return out


def _assert_failed(out: bytes, code: str):
    assert b"response.completed" not in out
    assert b"event: response.failed" in out
    frame = out.split(b"event: response.failed\ndata: ", 1)[1].split(b"\n\n", 1)[0]
    body = json.loads(frame)
    assert body["response"]["status"] == "failed"
    assert body["response"]["error"]["code"] == code


# --- success paths ---------------------------------------------------------

async def test_long_running_within_limits_completes(probe, fast_timeouts):
    # total elapsed (~0.3s) exceeds idle (0.15s) but no single gap does.
    steps = [CREATED] + [x for _ in range(6) for x in (0.05, DELTA)] + [COMPLETED]
    out = await _drain(_wrap(probe, steps))
    assert out.endswith(COMPLETED)
    assert b"response.failed" not in out
    assert probe.finalize[0]["execution_status"] == "ok"
    assert probe.finalize[0]["routing_meta"]["upstream_request_id"] == "req_up_1"
    assert (probe.finalize[0]["routing_meta"] or {}).get("stream_failure") is None
    assert probe.upstream_closed == 1 and probe.closed == 0 and probe.settled == 1


async def test_terminal_event_split_across_chunks_is_detected(probe, fast_timeouts):
    steps = [CREATED, COMPLETED[:20], COMPLETED[20:]]
    out = await _drain(_wrap(probe, steps))
    assert b"response.failed" not in out
    assert probe.finalize[0]["execution_status"] == "ok"


async def test_upstream_response_failed_passes_through_untouched(probe, fast_timeouts):
    failed = b'event: response.failed\ndata: {"type":"response.failed"}\n\n'
    out = await _drain(_wrap(probe, [CREATED, failed]))
    assert out == CREATED + failed  # no second synthetic terminal frame


# --- failure paths: explicit response.failed, never response.completed -----

async def test_slow_first_byte(probe, fast_timeouts):
    out = await _drain(_wrap(probe, [0.5, CREATED, COMPLETED]))
    _assert_failed(out, C.FAILURE_FIRST_BYTE_TIMEOUT)
    assert probe.finalize[0]["execution_status"] == "timeout"
    assert probe.finalize[0]["routing_meta"]["stream_failure"] == C.FAILURE_FIRST_BYTE_TIMEOUT
    assert probe.upstream_closed == 1


async def test_stalled_stream_idle_timeout(probe, fast_timeouts):
    out = await _drain(_wrap(probe, [CREATED, DELTA, 0.5, COMPLETED]))
    assert out.startswith(CREATED + DELTA)
    _assert_failed(out, C.FAILURE_IDLE_TIMEOUT)
    assert probe.finalize[0]["execution_status"] == "timeout"
    assert probe.upstream_closed == 1


async def test_total_timeout(probe, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 5.0)
    steps = [CREATED] + [x for _ in range(40) for x in (0.05, DELTA)] + [COMPLETED]
    out = await _drain(_wrap(probe, steps, deadline=0.3))
    _assert_failed(out, C.FAILURE_TOTAL_TIMEOUT)
    assert probe.finalize[0]["execution_status"] == "timeout"


async def test_truncated_stream_no_terminal_event(probe, fast_timeouts):
    out = await _drain(_wrap(probe, [CREATED, DELTA]))  # upstream just closes
    _assert_failed(out, C.FAILURE_TRUNCATED)
    assert probe.finalize[0]["execution_status"] == "error"
    assert probe.finalize[0]["decision"] == "error"


async def test_upstream_error_mid_stream(probe, fast_timeouts):
    err = httpx.ReadError("secret-token sk-live-123 reset by peer")
    out = await _drain(_wrap(probe, [CREATED, DELTA, err]))
    _assert_failed(out, C.FAILURE_UPSTREAM_ERROR)
    assert b"sk-live-123" not in out  # exception text never reaches the client
    assert probe.finalize[0]["execution_status"] == "error"
    assert "sk-live-123" not in json.dumps(probe.finalize[0]["result_summary"])


@pytest.mark.parametrize("exc", [
    httpx.RemoteProtocolError("peer closed connection"),
    httpx.ConnectError("proxy failure"),
])
async def test_failure_before_first_byte_and_proxy_failure(probe, fast_timeouts, exc):
    out = await _drain(_wrap(probe, [exc]))
    _assert_failed(out, C.FAILURE_UPSTREAM_ERROR)
    assert probe.finalize[0]["execution_status"] == "error"
    assert probe.settled == 1 and len(probe.finalize) == 1


async def test_non_responses_operation_keeps_abort_semantics(probe, fast_timeouts):
    with pytest.raises(asyncio.TimeoutError):
        await _drain(_wrap(probe, [b"data: x\n\n", 0.5], operation="/v1/embeddings"))
    assert probe.finalize[0]["execution_status"] == "timeout"


# --- cancellation / client disconnect --------------------------------------

async def test_client_disconnect_cancels_upstream_and_cleans_up_once(probe, fast_timeouts, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 30.0)
    resp = _wrap(probe, [CREATED, 30.0, COMPLETED], deadline=60.0)
    got: list[bytes] = []

    async def consume():
        async for chunk in resp.body_iterator:
            got.append(chunk)

    task = asyncio.ensure_future(consume())
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert got == [CREATED]
    assert probe.upstream_closed == 1
    assert len(probe.finalize) == 1 and probe.finalize[0]["execution_status"] == "interrupted"
    assert probe.settled == 1  # reservation settled exactly once
    assert b"response.failed" not in b"".join(got)


async def test_client_aclose_runs_cleanup_once(probe, fast_timeouts):
    resp = _wrap(probe, [CREATED, DELTA, COMPLETED])
    it = resp.body_iterator
    assert await it.__anext__() == CREATED
    await it.aclose()
    await it.aclose()  # idempotent
    assert probe.upstream_closed == 1
    assert len(probe.finalize) == 1 and probe.finalize[0]["execution_status"] == "interrupted"
    assert probe.settled == 1


async def test_legacy_wrapper_truncated_stream(fast_timeouts):
    from app.modules.guard.gateway_v2_stream import _wrap_v2_stream_record_legacy
    import time
    calls = []
    bg = MagicMock()
    bg.add_task = lambda fn, *a, **kw: calls.append(kw)
    resp = _wrap_v2_stream_record_legacy(
        StreamingResponse(_upstream([CREATED]), media_type="text/event-stream"),
        background=bg, workspace_id="ws", clerk_user_id=None, ai_tool=None, provider="openai",
        model="gpt", body={}, prompt_summary="", user_email=None, conductai_run_id=None,
        conductai_workflow=None, conductai_workflow_id=None, hook_session_id=None,
        routing_meta={}, agent_identity_id=None, route=RESPONSES, ingress_decision="allowed",
        ingress_rule_id=None, started_monotonic=time.monotonic(), record_audit_fn=lambda *a, **k: None,
        upstream_request_id="req_up_2",
    )
    out = await _drain(resp)
    _assert_failed(out, C.FAILURE_TRUNCATED)
    assert len(calls) == 1 and calls[0]["execution_status"] == "error"
    assert calls[0]["routing_meta"]["upstream_request_id"] == "req_up_2"


# --- guard unit + correlation ----------------------------------------------

async def test_guarded_stream_never_retries_after_bytes():
    pulls = {"n": 0}

    async def up():
        pulls["n"] += 1
        yield CREATED
        raise httpx.ReadError("boom")

    st = StreamState()
    out = b"".join([c async for c in guarded_stream(
        up(), timeouts=StreamTimeouts(1, 1, 5), started_monotonic=__import__("time").monotonic(),
        state=st, protocol=C.PROTOCOL_RESPONSES)])
    assert pulls["n"] == 1 and st.failed and b"response.completed" not in out


def test_failure_frame_is_valid_sse_without_completed():
    frame = build_failure_frame(C.FAILURE_IDLE_TIMEOUT, "m", request_id="rid")
    assert frame.startswith(b"event: response.failed\ndata: ") and frame.endswith(b"\n\n")
    assert b"response.completed" not in frame


def test_correlation_ids_sanitized():
    assert extract_ingress_request_id({"x-request-id": "abc-123"}) == "abc-123"
    assert extract_ingress_request_id({"x-request-id": "a b"}) is None
    assert extract_ingress_request_id({"cf-ray": "8f1-SJC"}) == "8f1-SJC"
    assert len(extract_ingress_request_id({"x-request-id": "a" * 500})) == C.MAX_CORRELATION_ID_LEN
    assert extract_upstream_request_id({"openai-request-id": "req_9"}) == "req_9"
    assert extract_upstream_request_id({}) is None


def test_resolve_timeouts_defaults_and_disable(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 0)
    t = resolve_timeouts(300.0)
    assert t.total == 300.0 and t.idle is None and t.first_byte == 120.0
    assert C.DEFAULT_IDLE_TIMEOUT_SECONDS == 300.0


async def test_streaming_health_probe_ends_with_terminal_event():
    from app.main import stream_health
    resp = await stream_health()
    out = await _drain(resp)
    assert out.count(b"probe.chunk") >= C.HEALTH_PROBE_FRAMES
    assert out.rstrip().endswith(b'"probe":true}')
    assert resp.media_type == "text/event-stream"
