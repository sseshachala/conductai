"""#2685 follow-up -- terminal failure frames for Anthropic Messages and
OpenAI chat-completions streams. Mirrors the Responses cases: a failed stream
ends with a protocol-native error frame and never a success terminal."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.modules.guard import gateway_stream_constants as C
from app.modules.guard.gateway_stream_guard import stream_protocol
from tests.guard.test_gateway_stream_reliability import (  # noqa: F401 - fixtures
    _drain, _wrap, anyio_backend, fast_timeouts, probe,
)

pytestmark = pytest.mark.anyio("asyncio")

ANTH = "/gateway/v1/anthropic/v1/messages"
CHAT = "/gateway/v1/openai/v1/chat/completions"
A_START = b'event: message_start\ndata: {"type":"message_start"}\n\n'
A_DELTA = b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"text":"x"}}\n\n'
A_STOP = b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
A_ERR = b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"up"}}\n\n'
C_DELTA = b'data: {"choices":[{"delta":{"content":"x"},"finish_reason":null}]}\n\n'
C_FINISH = b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
C_DONE = b"data: [DONE]\n\n"
C_ERR = b'data: {"error":{"message":"up","type":"server_error"}}\n\n'

CASES = {
    "anthropic": dict(op=ANTH, start=A_START, delta=A_DELTA, ok=[A_STOP], passthru=A_ERR),
    "chat": dict(op=CHAT, start=C_DELTA, delta=C_DELTA, ok=[C_FINISH, C_DONE], passthru=C_ERR),
}


@pytest.fixture(params=sorted(CASES))
def case(request):
    return request.param, CASES[request.param]


def _assert_no_success(proto, out):
    if proto == "anthropic":
        assert b"message_stop" not in out
    else:
        assert b"[DONE]" not in out and b'"finish_reason":"stop"' not in out


def _assert_failure_frame(proto, out, code):
    _assert_no_success(proto, out)
    if proto == "anthropic":
        frame = out.split(b"event: error\ndata: ", 1)[1].split(b"\n\n", 1)[0]
        body = json.loads(frame)
        assert body["type"] == "error" and body["error"]["type"] == "api_error"
        assert code in body["error"]["message"]
    else:
        last = [ln for ln in out.split(b"\n\n") if ln.strip()][-1]
        body = json.loads(last[len(b"data: "):])
        assert body["error"]["code"] == code and body["error"]["type"] == code


def test_stream_protocol_routing():
    assert stream_protocol("/gateway/v1/anthropic/v1/messages") == C.PROTOCOL_ANTHROPIC
    assert stream_protocol("/v1/chat/completions") == C.PROTOCOL_CHAT
    assert stream_protocol("/openai/v1/responses/") == C.PROTOCOL_RESPONSES
    assert stream_protocol("/v1/embeddings") is None


async def test_success_passthrough_no_extra_frames(probe, fast_timeouts, case):
    proto, c = case
    steps = [c["start"], c["delta"], *c["ok"]]
    out = await _drain(_wrap(probe, steps, operation=c["op"]))
    assert out == b"".join(steps)
    assert probe.finalize[0]["execution_status"] == "ok"
    assert probe.settled == 1 and probe.upstream_closed == 1


async def test_first_byte_timeout(probe, fast_timeouts, case):
    proto, c = case
    out = await _drain(_wrap(probe, [0.5, c["start"], *c["ok"]], operation=c["op"]))
    _assert_failure_frame(proto, out, C.FAILURE_FIRST_BYTE_TIMEOUT)
    assert probe.finalize[0]["execution_status"] == "timeout"
    assert probe.finalize[0]["routing_meta"]["stream_failure"] == C.FAILURE_FIRST_BYTE_TIMEOUT


async def test_idle_stall(probe, fast_timeouts, case):
    proto, c = case
    out = await _drain(_wrap(probe, [c["start"], c["delta"], 0.5, *c["ok"]], operation=c["op"]))
    assert out.startswith(c["start"] + c["delta"])
    _assert_failure_frame(proto, out, C.FAILURE_IDLE_TIMEOUT)
    assert probe.finalize[0]["execution_status"] == "timeout" and probe.upstream_closed == 1


async def test_total_timeout(probe, monkeypatch, case):
    from app.core.config import settings
    proto, c = case
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 5.0)
    steps = [c["start"]] + [x for _ in range(40) for x in (0.05, c["delta"])] + c["ok"]
    out = await _drain(_wrap(probe, steps, operation=c["op"], deadline=0.3))
    _assert_failure_frame(proto, out, C.FAILURE_TOTAL_TIMEOUT)


async def test_truncated(probe, fast_timeouts, case):
    proto, c = case
    out = await _drain(_wrap(probe, [c["start"], c["delta"]], operation=c["op"]))
    _assert_failure_frame(proto, out, C.FAILURE_TRUNCATED)
    assert probe.finalize[0]["execution_status"] == "error"


async def test_chat_finish_reason_without_done_is_terminal(probe, fast_timeouts):
    out = await _drain(_wrap(probe, [C_DELTA, C_FINISH], operation=CHAT))
    assert out == C_DELTA + C_FINISH


async def test_mid_stream_upstream_error_hides_exception_text(probe, fast_timeouts, case):
    proto, c = case
    err = httpx.ReadError("sk-live-123 reset")
    out = await _drain(_wrap(probe, [c["start"], c["delta"], err], operation=c["op"]))
    _assert_failure_frame(proto, out, C.FAILURE_UPSTREAM_ERROR)
    assert b"sk-live-123" not in out
    assert probe.finalize[0]["execution_status"] == "error"


async def test_failure_before_first_byte(probe, fast_timeouts, case):
    proto, c = case
    out = await _drain(_wrap(probe, [httpx.ConnectError("proxy")], operation=c["op"]))
    _assert_failure_frame(proto, out, C.FAILURE_UPSTREAM_ERROR)
    assert len(probe.finalize) == 1 and probe.settled == 1


async def test_upstream_error_event_passes_through_untouched(probe, fast_timeouts, case):
    proto, c = case
    out = await _drain(_wrap(probe, [c["start"], c["passthru"]], operation=c["op"]))
    assert out == c["start"] + c["passthru"]  # no second synthetic frame


async def test_client_disconnect_cleans_up_once(probe, fast_timeouts, monkeypatch, case):
    from app.core.config import settings
    proto, c = case
    monkeypatch.setattr(settings, "gateway_stream_idle_timeout_seconds", 30.0)
    resp = _wrap(probe, [c["start"], 30.0, *c["ok"]], operation=c["op"], deadline=60.0)
    got = []

    async def consume():
        async for ch in resp.body_iterator:
            got.append(ch)

    task = asyncio.ensure_future(consume())
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert got == [c["start"]]
    assert probe.upstream_closed == 1 and len(probe.finalize) == 1 and probe.settled == 1
    assert probe.finalize[0]["execution_status"] == "interrupted"
    _assert_no_success(proto, b"".join(got))


async def test_unknown_operation_keeps_abort(probe, fast_timeouts):
    with pytest.raises(asyncio.TimeoutError):
        await _drain(_wrap(probe, [b"x\n", 0.5], operation="/v1/embeddings"))
    assert probe.finalize[0]["execution_status"] == "timeout"
