"""Decode Bedrock InvokeModelWithResponseStream frames into Anthropic SSE."""

from __future__ import annotations

import base64
import json
import struct
from collections.abc import AsyncIterator
from typing import Any

import httpx
import structlog
from botocore.eventstream import EventStreamBuffer, EventStreamMessage, ParserError

from app.modules.guard.bedrock_constants import BEDROCK, STREAM_ERROR, STREAM_EVENTS
from app.runtime.bedrock_reply import ReplyChecks, check_usage

log = structlog.get_logger(__name__)


def _chunk(frame: EventStreamMessage) -> dict[str, Any]:
    if (
        frame.headers.get(":message-type") != "event"
        or frame.headers.get(":event-type") != "chunk"
    ):
        # Runtime can signal an error inside a successful HTTP response.
        raise ValueError("Unexpected AWS event")
    envelope = json.loads(frame.payload)
    event = json.loads(base64.b64decode(envelope["bytes"], validate=True))
    if not isinstance(event, dict) or event.get("type") not in STREAM_EVENTS:
        raise ValueError("Unsupported Claude event")
    return event


class _Message:
    """Release the terminal event only after the entire AWS stream is verified."""

    def __init__(self, checks: ReplyChecks) -> None:
        self.checks = checks
        self.started = False
        self.seen: set[int] = set()
        self.blocks: dict[int, dict[str, Any]] = {}
        self.arguments: dict[int, list[str]] = {}
        self.final_delta: bytes | None = None
        self.terminal: bytes | None = None

    def _block(self, event: dict[str, Any]) -> bool:
        index = event["index"]
        if type(index) is not int or index < 0 or self.final_delta is not None:
            raise ValueError("Unexpected content index")
        if event["type"] == "content_block_start":
            if index in self.seen:
                raise ValueError("Reused content index")
            self.seen.add(index)
            self.blocks[index] = event["content_block"]
        elif event["type"] == "content_block_delta":
            block = self.blocks[index]
            delta = event["delta"]
            if delta["type"] == "input_json_delta":
                if block["type"] != "tool_use" or block.get("input") != {}:
                    raise ValueError("Unexpected tool input fragments")
                # Claude can send a single empty fragment for a parameterless
                # tool. Leave the initial {} intact for the Gateway's SSE gate.
                if delta["partial_json"] == "":
                    return False
                self.arguments.setdefault(index, []).append(delta["partial_json"])
            elif block["type"] == "tool_use":
                raise ValueError("Unexpected tool delta")
        else:
            block = self.blocks.pop(index)
            if index in self.arguments:
                raw = "".join(self.arguments.pop(index))
                if raw:
                    block = dict(block, input=json.loads(raw))
            self.checks.block(block)
        return True

    def feed(self, event: dict[str, Any]) -> bytes | None:
        kind = event["type"]
        if self.terminal is not None:
            raise ValueError("Data after message_stop")
        wire = f"event: {kind}\ndata: {json.dumps(event, allow_nan=False)}\n\n".encode()
        if kind == "message_start":
            if self.started or event["message"]["role"] != "assistant":
                raise ValueError("Invalid message start")
            check_usage(event["message"]["usage"], "input_tokens")
            self.started = True
        elif kind != "ping" and not self.started:
            raise ValueError("Missing message start")
        elif kind.startswith("content_block_"):
            if not self._block(event):
                return None
        elif kind == "message_delta":
            if self.blocks or self.final_delta is not None:
                raise ValueError("Unexpected message delta")
            self.checks.finish(event["delta"]["stop_reason"], event["usage"])
            # Consumers may act on stop_reason before observing message_stop.
            self.final_delta = wire
            return None
        elif kind == "message_stop":
            if self.final_delta is None:
                raise ValueError("Missing stop reason")
            self.terminal = self.final_delta + wire
            return None
        return wire


async def decode_events(
    source: AsyncIterator[bytes], target_id: str, checks: ReplyChecks
) -> AsyncIterator[bytes]:
    """Use Botocore's frame lengths and CRC checks even across HTTP chunk boundaries."""
    buffer = EventStreamBuffer()
    message = _Message(checks)
    pending = 0
    try:
        async for data in source:
            pending += len(data)
            buffer.add_data(data)
            for frame in buffer:
                pending -= frame.prelude.total_length
                event = message.feed(_chunk(frame))
                if event is not None:
                    yield event
        if pending or message.terminal is None:
            raise ValueError("Incomplete stream")
        yield message.terminal
    except (
        ParserError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
        struct.error,
    ):
        log.warning(STREAM_ERROR, target_id=target_id, provider=BEDROCK)
        raise httpx.RemoteProtocolError(
            "Invalid or incomplete Bedrock stream."
        ) from None
