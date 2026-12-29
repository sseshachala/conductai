"""Vault, publish, policy and wire contract for a native Claude target."""

from __future__ import annotations

import base64
import json
import logging
import secrets
import struct
import zlib
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
import structlog
from botocore.credentials import Credentials
from fastapi import HTTPException

from app.modules.guard.bedrock_constants import EVENT_STREAM
from app.modules.guard.gateway_config import NativeHTTPTarget
from app.modules.guard.gateway_v2_execute import _execute_v2
from app.modules.guard.gateway_v2_plan import _build_v2_plan
from app.modules.guard.tools_native_stream_gate import wrap_native_tool_stream
from app.modules.guard.tools_stream_gate import StreamGateOutcome, StreamGateStatus
from app.routers.env_vars import EnvVarUpsert, _resolve_identity
from app.routers.gateway_profiles_v2_helpers import (
    _validate_working_copy,
    _verify_credentials_exist,
)
from app.runtime.attempt_coordinator import AttemptCoordinator, PolicyBlock
from app.runtime.bedrock_transport import _signed_request
from app.runtime.gateway_v2_bridge import CredentialsUnavailable
from app.runtime.http_passthrough_transport import HTTPPassthroughTransport
from app.runtime.litellm_transport import LiteLLMTransport
from app.runtime.native_http_transport import NativeHTTPTransport

MODEL = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
ENV = str(UUID(int=1))
WORKSPACE = str(UUID(int=2))
REF = f"vault://{ENV}/bedrock"
PAYLOAD = {
    "model": "cond-12345678-writer",
    "messages": [{"role": "user", "content": "hello"}],
    "system": "Briefly",
    "max_tokens": 32,
    "temperature": 0,
}
TOOL_BODY = dict(
    PAYLOAD, tools=[{"name": "lookup", "input_schema": {"type": "object"}}]
)
REPLY = {
    "type": "message",
    "role": "assistant",
    "model": MODEL,
    "content": [{"type": "text", "text": "hello"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 12, "output_tokens": 3},
}


def profile(**changes: Any) -> dict:
    target = {
        "id": "primary",
        "transport": "native_http",
        "provider": "bedrock",
        "model": MODEL,
        "credential_ref": REF,
        "provider_options": {"region": "us-east-1"},
        **changes,
    }
    return {
        "name": "Writer",
        "model_alias": "writer",
        "accepts": ["anthropic_messages"],
        "targets": [target],
    }


def plan(db: Any, config: dict | None = None) -> Any:
    saved = _validate_working_copy(config or profile())
    loaded = _validate_working_copy(json.loads(saved.model_dump_json()))
    resolved = SimpleNamespace(profile=loaded, revision_id=UUID(int=3))
    return _build_v2_plan(
        db=db,
        workspace_id=WORKSPACE,
        provider="anthropic",
        upstream_path="/v1/messages",
        cond_code="12345678",
        body=PAYLOAD,
        resolved=resolved,
    )


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch) -> dict:
    values = {}
    fields = {
        "BEDROCK_ACCESS_KEY_ID": "ASIA" + secrets.token_hex(8).upper(),
        "BEDROCK_SECRET_ACCESS_KEY": secrets.token_hex(20),
        "BEDROCK_SESSION_TOKEN": secrets.token_hex(12),
    }
    for key, value in fields.items():
        handle, field = _resolve_identity(EnvVarUpsert(key=key, value=value))
        assert handle == "bedrock"
        values[field] = value

    def get(_db: Any, workspace: str, name: str, environment_id: str) -> dict:
        assert (workspace, environment_id, name) == (WORKSPACE, ENV, "bedrock")
        return values

    monkeypatch.setattr("app.modules.guard.gateway_credentials.get_credential", get)
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", secrets.token_hex())
    monkeypatch.setenv("AWS_ENDPOINT_URL", "https://wrong.invalid")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.setattr("app.runtime.bedrock_transport.validate_outbound_url", Mock())
    return values


def frame(event: dict, kind: str = "event") -> bytes:
    """A real AWS event-stream frame with both checksums."""
    data = base64.b64encode(json.dumps(event).encode()).decode()
    payload = json.dumps({"bytes": data}).encode()
    headers = b""
    for name, value in [(b":message-type", kind.encode()), (b":event-type", b"chunk")]:
        headers += bytes([len(name)]) + name + struct.pack(">BH", 7, len(value)) + value
    prelude = struct.pack(">II", 16 + len(headers) + len(payload), len(headers))
    packet = prelude + struct.pack(">I", zlib.crc32(prelude)) + headers + payload
    return packet + struct.pack(">I", zlib.crc32(packet))


START = frame(
    {
        "type": "message_start",
        "message": {
            "role": "assistant",
            "usage": {"input_tokens": 12, "output_tokens": 1},
        },
    }
)
STOP = frame({"type": "message_stop"})


def tool(index: int, call_id: str = "one") -> bytes:
    return frame(
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {
                "type": "tool_use",
                "name": "lookup",
                "id": call_id,
                "input": {},
            },
        }
    ) + frame({"type": "content_block_stop", "index": index})


def finish(reason: str) -> bytes:
    return (
        frame(
            {
                "type": "message_delta",
                "delta": {"stop_reason": reason},
                "usage": {"output_tokens": 12},
            }
        )
        + STOP
    )


EVENTS = b"".join(
    [
        START,
        frame(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            }
        ),
        frame(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "hello"},
            }
        ),
        frame({"type": "content_block_stop", "index": 0}),
        frame(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 3},
            }
        ),
        STOP,
    ]
)


class Wire(httpx.AsyncByteStream):
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for i in range(0, len(self.data), 37):
            yield self.data[i : i + 37]

    async def aclose(self) -> None:
        self.closed = True


@pytest_asyncio.fixture
async def wire(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SimpleNamespace]:
    state = SimpleNamespace(
        requests=[], source=Wire(EVENTS), status=200, error=b"", reply=REPLY
    )

    async def send(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        if state.status != 200:
            return httpx.Response(state.status, content=state.error)
        if request.url.path.endswith("/invoke"):
            return httpx.Response(200, json=state.reply)
        return httpx.Response(
            200, headers={"content-type": EVENT_STREAM}, stream=state.source
        )

    native = NativeHTTPTransport()
    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        native._client = client
        engine = AttemptCoordinator(
            native_http_transport=native,
            sdk_transport=LiteLLMTransport(native_transport=native),
            http_passthrough_transport=HTTPPassthroughTransport(),
        )

        async def get_coordinator() -> AttemptCoordinator:
            return engine

        monkeypatch.setattr(
            "app.runtime.gateway_transports.get_coordinator", get_coordinator
        )
        yield state


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_signed_messages_and_attribution(
    vault: dict, wire: Any, stream: bool
) -> None:
    request_plan = plan(Mock())
    with pytest.raises(CredentialsUnavailable):
        request_plan.credential_resolver(REF)
    result = await _execute_v2(
        plan=request_plan,
        body=dict(PAYLOAD, stream=stream),
        stream=stream,
        client_headers={
            "anthropic-beta": "feature-a,feature-b",
            "authorization": "caller",
        },
    )
    if stream:
        data = b"".join([part async for part in result.body_iterator])
        assert result.media_type == "text/event-stream"
        assert data.endswith(b'event: message_stop\ndata: {"type": "message_stop"}\n\n')
        assert b'"output_tokens": 3' in data and wire.source.closed
        assert data == bytes(request_plan.upstream_body)
    else:
        data = result.body
        assert json.loads(data) == REPLY
        assert json.loads(request_plan.upstream_body) == REPLY
    (request,) = wire.requests
    operation = "invoke-with-response-stream" if stream else "invoke"
    assert request.url.host == "bedrock-runtime.us-east-1.amazonaws.com"
    assert request.url.path == f"/model/{MODEL}/{operation}"
    assert b"%3A0/" in request.url.raw_path
    assert "x-api-key" not in request.headers
    auth = request.headers["authorization"]
    assert auth.startswith(f"AWS4-HMAC-SHA256 Credential={vault['AWS_ACCESS_KEY_ID']}/")
    assert "/us-east-1/bedrock/aws4_request" in auth
    assert request.headers["x-amz-security-token"] == vault["AWS_SESSION_TOKEN"]
    assert json.loads(request.content) == {
        **{k: v for k, v in PAYLOAD.items() if k != "model"},
        "anthropic_version": "bedrock-2023-05-31",
        "anthropic_beta": ["feature-a", "feature-b"],
    }
    (attempt,) = request_plan.last_meta["attempts"]
    assert attempt["provider_or_integration"] == "bedrock"
    assert attempt["operation"] == "anthropic_messages"
    assert attempt["model"] == MODEL and attempt["succeeded"]
    assert all(v not in repr(request_plan.last_meta) for v in vault.values())


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"region": "us-east-1.evil.invalid"},
        {"region": "us-east-1", "endpoint": "override"},
    ],
)
def test_invalid_endpoint(options: dict) -> None:
    with pytest.raises(HTTPException):
        _validate_working_copy(profile(provider_options=options))


def test_catalog_rejects_other_models_and_operations() -> None:
    with pytest.raises(HTTPException):
        _validate_working_copy(profile(model="amazon.nova-lite-v1:0"))
    for op in ("openai_responses", "openai_chat_completions", "anthropic_count_tokens"):
        with pytest.raises(HTTPException):
            _validate_working_copy(dict(profile(), accepts=[op]))


def test_debug_logging_redacts_signed_headers(
    vault: dict, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    from app.core.logging import settings, setup_logging

    root = logging.getLogger()
    monkeypatch.setattr(settings, "log_level", "DEBUG")
    monkeypatch.setattr(root, "handlers", list(root.handlers))
    monkeypatch.setattr(root, "level", root.level)
    auth = logging.getLogger("botocore.auth")
    monkeypatch.setattr(auth, "level", logging.NOTSET)
    original = structlog.get_config()
    try:
        setup_logging()
        credentials = Credentials(
            vault["AWS_ACCESS_KEY_ID"],
            vault["AWS_SECRET_ACCESS_KEY"],
            vault["AWS_SESSION_TOKEN"],
        )
        target = _validate_working_copy(profile()).targets[0]
        assert isinstance(target, NativeHTTPTarget)
        request = _signed_request(target, credentials, b"{}", True)
        assert request.headers["x-amz-security-token"] == vault["AWS_SESSION_TOKEN"]
        output = repr(capsys.readouterr())
        assert all(value not in output for value in vault.values())
    finally:
        structlog.configure(**original)


@pytest.mark.parametrize(
    "field", ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"]
)
def test_missing_credentials_fail_at_publish_and_resolution(
    vault: dict, field: str
) -> None:
    db = Mock()
    saved = _validate_working_copy(profile())
    _verify_credentials_exist(db, WORKSPACE, saved)
    del vault[field]
    with pytest.raises(HTTPException) as publish:
        _verify_credentials_exist(db, WORKSPACE, saved)
    assert publish.value.status_code == 400
    with pytest.raises(HTTPException) as resolve:
        plan(db)
    assert resolve.value.status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403, 429, 503])
async def test_redacts_errors(vault: dict, wire: Any, status: int, capsys: Any) -> None:
    wire.status = status
    canary = vault["AWS_SESSION_TOKEN"]
    wire.error = canary.encode()
    request_plan = plan(Mock())
    with pytest.raises(HTTPException) as error:
        await _execute_v2(plan=request_plan, body=PAYLOAD)
    assert len(wire.requests) == 1
    assert canary not in repr(request_plan.last_meta)
    assert canary not in str(error.value.detail)
    assert canary not in repr(capsys.readouterr())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        b"",
        START,
        START + STOP,
        EVENTS[:-1],
        EVENTS + b"x",
        EVENTS + STOP,
        START + tool(0) + tool(0, "two") + finish("tool_use"),
        START + tool(-1) + finish("tool_use"),
        START + tool(0) + tool(1) + finish("tool_use"),
        START + tool(0) + finish("end_turn"),
        START + finish("tool_use"),
        START
        + frame({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
        + STOP,
        START + frame({}, "exception"),
        START[:-1] + bytes([START[-1] ^ 1]),
    ],
)
async def test_bad_stream_aborts_and_closes(
    vault: dict, wire: Any, data: bytes
) -> None:
    wire.source = Wire(data)
    result = await _execute_v2(plan=plan(Mock()), body=TOOL_BODY, stream=True)
    seen = []
    with pytest.raises(httpx.RemoteProtocolError):
        async for chunk in result.body_iterator:
            seen.append(chunk)
    assert b"message_stop" not in b"".join(seen)
    assert b"message_delta" not in b"".join(seen)
    assert wire.source.closed and len(wire.requests) == 1


@pytest.mark.asyncio
async def test_tool_messages_stream_to_completion(vault: dict, wire: Any) -> None:
    wire.source = Wire(START + tool(0) + tool(1, "two") + finish("tool_use"))
    result = await _execute_v2(plan=plan(Mock()), body=TOOL_BODY, stream=True)
    data = b"".join([chunk async for chunk in result.body_iterator])
    assert data.count(b"event: content_block_start") == 2
    assert data.count(b"event: message_stop") == 1
    assert wire.source.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["end_turn", "tool_use"])
async def test_refuses_inconsistent_tool_reply(
    vault: dict, wire: Any, stop: str
) -> None:
    block = {"type": "tool_use", "name": "lookup", "id": "one", "input": {}}
    wire.reply = dict(
        REPLY,
        content=[block] if stop == "end_turn" else [block, block],
        stop_reason=stop,
    )
    with pytest.raises(HTTPException):
        await _execute_v2(plan=plan(Mock()), body=TOOL_BODY)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, args",
    [
        ("other", {"city": "Boston"}),
        ("lookup", {"city": 42}),
        ("lookup", {}),
        ("lookup", {"city": "Paris"}),
    ],
)
async def test_validate_entire_tool_batch(
    vault: dict, wire: Any, name: str, args: dict
) -> None:
    schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    }
    body = dict(PAYLOAD, tools=[{"name": "lookup", "input_schema": schema}])
    good = {
        "type": "tool_use",
        "name": "lookup",
        "id": "first",
        "input": {"city": "Boston"},
    }
    second = dict(good, name=name, id="second", input=args)
    wire.reply = dict(REPLY, content=[good, second], stop_reason="tool_use")
    prefix = START + frame(
        {"type": "content_block_start", "index": 0, "content_block": good}
    )
    prefix += frame({"type": "content_block_stop", "index": 0})
    prefix += frame(
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": dict(second, input={}),
        }
    )
    prefix += frame(
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": json.dumps(args)},
        }
    )
    wire.source = Wire(
        prefix + frame({"type": "content_block_stop", "index": 1}) + finish("tool_use")
    )
    stream = await _execute_v2(plan=plan(Mock()), body=body, stream=True)
    if args == {"city": "Paris"}:
        assert (await _execute_v2(plan=plan(Mock()), body=body)).status_code == 200
        assert b"message_stop" in b"".join(
            [part async for part in stream.body_iterator]
        )
    else:
        with pytest.raises(HTTPException):
            await _execute_v2(plan=plan(Mock()), body=body)
        with pytest.raises(httpx.RemoteProtocolError):
            async for part in stream.body_iterator:
                assert b"message_stop" not in part
    assert wire.source.closed


@pytest.mark.asyncio
async def test_no_argument_tool_survives_native_gate(vault: dict, wire: Any) -> None:
    start = frame(
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {
                "type": "tool_use",
                "name": "lookup",
                "id": "one",
                "input": {},
            },
        }
    )
    empty = frame(
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": ""},
        }
    )
    end = frame({"type": "content_block_stop", "index": 0})
    wire.source = Wire(START + start + empty + end + finish("tool_use"))
    result = await _execute_v2(plan=plan(Mock()), body=TOOL_BODY, stream=True)
    outcome = StreamGateOutcome()
    guarded = wrap_native_tool_stream(
        result.body_iterator, operation="anthropic_messages", outcome=outcome
    )
    data = b"".join([part async for part in guarded])
    assert outcome.status == StreamGateStatus.OK
    assert b'"partial_json": "{}"' in data
    assert data.count(b"event: message_stop") == 1
    assert wire.source.closed


def test_messages_only_target_rejects_chat_before_dispatch(vault: dict) -> None:
    saved = _validate_working_copy(profile())
    with pytest.raises(HTTPException) as exc:
        _build_v2_plan(
            db=Mock(),
            workspace_id=WORKSPACE,
            cond_code="12345678",
            provider="openai",
            upstream_path="/v1/chat/completions",
            body={"messages": [], "max_completion_tokens": 47},
            resolved=SimpleNamespace(profile=saved, revision_id=UUID(int=3)),
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_policy_block_prevents_dispatch(vault: dict, wire: Any) -> None:
    async def deny(target: Any) -> PolicyBlock:
        assert target.provider == "bedrock" and target.model == MODEL
        return PolicyBlock(rule_id="fixture", message="denied")

    with pytest.raises(HTTPException) as error:
        await _execute_v2(plan=plan(Mock()), body=PAYLOAD, policy_check=deny)
    assert error.value.status_code == 451
    assert not wire.requests
