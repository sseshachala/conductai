"""Long tool-call streams must not be cut while held for validation (#2685).

A coding agent writing a large file streams one tool call for minutes. The
native tool gate holds the whole reply until it can be validated, so the
client and the stream watchdog must still see protocol keep-alives, and the
stream-body wall clock must not stop at the profile's header timeout.
"""
from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

from app.modules.guard import gateway_stream_constants as C
from app.modules.guard.gateway_stream_guard import (
    StreamState,
    StreamTimeouts,
    guarded_stream,
    stream_total_seconds,
)
from app.modules.guard.tools_native_stream_gate import wrap_native_tool_stream
from app.modules.guard.tools_stream_gate import StreamGateOutcome, StreamGateStatus
from app.runtime.accounting.normalizers.sse import parse_all
from tests.guard.test_gateway_native_tool_protocols import events


async def slow_source(records, *, delay):
    for record in records:
        await asyncio.sleep(delay)
        yield f"event: {record['type']}\ndata: {json.dumps(record)}\n\n".encode()


async def collect(operation, *, delay, keepalive):
    outcome = StreamGateOutcome()
    chunks = [chunk async for chunk in wrap_native_tool_stream(
        slow_source(events(operation), delay=delay), operation=operation, outcome=outcome,
        policy_check=AsyncMock(return_value=(True, None)), keepalive_seconds=keepalive)]
    return chunks, outcome


@pytest.mark.asyncio
async def test_held_anthropic_tool_stream_sends_ping_events():
    chunks, outcome = await collect("anthropic_messages", delay=0.05, keepalive=0.01)
    assert outcome.status == StreamGateStatus.OK
    assert C.ANTHROPIC_PING_FRAME in chunks
    parsed = parse_all(b"".join(chunks))
    kinds = [event.event for event in parsed]
    assert "ping" in kinds and kinds[-1] == "message_stop"
    # Pings arrive before the held reply, which is replayed intact.
    assert kinds.index("ping") < kinds.index("message_start")
    assert sum(kind == "content_block_start" for kind in kinds) == 1


@pytest.mark.asyncio
async def test_held_responses_tool_stream_sends_sse_comments_only():
    chunks, outcome = await collect("openai_responses", delay=0.05, keepalive=0.01)
    assert outcome.status == StreamGateStatus.OK
    assert C.SSE_COMMENT_KEEPALIVE in chunks
    assert C.ANTHROPIC_PING_FRAME not in chunks
    assert parse_all(b"".join(chunks))[-1].event == "response.completed"


@pytest.mark.asyncio
async def test_fast_stream_sends_no_keepalive():
    chunks, _ = await collect("anthropic_messages", delay=0, keepalive=5)
    assert C.ANTHROPIC_PING_FRAME not in chunks


@pytest.mark.asyncio
async def test_keepalive_never_drops_upstream_bytes():
    fast, _ = await collect("anthropic_messages", delay=0, keepalive=5)
    slow, _ = await collect("anthropic_messages", delay=0.03, keepalive=0.005)
    strip = [chunk for chunk in slow if chunk != C.ANTHROPIC_PING_FRAME]
    assert b"".join(strip) == b"".join(fast)


@pytest.mark.asyncio
async def test_watchdog_does_not_time_out_a_held_tool_stream():
    # First-byte and idle are shorter than the whole reply but longer than
    # the keep-alive interval: the stream must complete, not fail.
    gate = wrap_native_tool_stream(
        slow_source(events("anthropic_messages"), delay=0.04), operation="anthropic_messages",
        outcome=StreamGateOutcome(), policy_check=AsyncMock(return_value=(True, None)),
        keepalive_seconds=0.01)
    state = StreamState()
    data = b"".join([chunk async for chunk in guarded_stream(
        gate, timeouts=StreamTimeouts(first_byte=0.1, idle=0.1, total=5),
        started_monotonic=time.monotonic(), state=state,
        protocol=C.PROTOCOL_ANTHROPIC)])
    assert state.failure_code is None
    assert parse_all(data)[-1].event == "message_stop"


def test_stream_body_cap_never_drops_below_floor():
    assert stream_total_seconds(None) is None
    assert stream_total_seconds(120) == C.STREAM_TOTAL_TIMEOUT_FLOOR_SECONDS
    assert stream_total_seconds(7200) == 7200
