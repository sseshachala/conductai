"""A signed Claude Messages attempt using the Gateway's shared HTTP pool."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
import structlog
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

from app.core.egress import validate_outbound_url
from app.modules.guard.bedrock_constants import (
    BEDROCK,
    BEDROCK_VERSION,
    EVENT_STREAM,
    INVOKE,
    INVOKE_STREAM,
    JSON_MEDIA_TYPE,
    RUNTIME_ENDPOINT,
    SIGNING_ERROR,
    SSE,
    VENDOR_VERSION,
)
from app.runtime.bedrock_reply import ReplyChecks, check_usage
from app.runtime.bedrock_stream import decode_events
from app.runtime.native_http_transport import StreamingUpstream

if TYPE_CHECKING:
    from botocore.credentials import Credentials

    from app.modules.guard.gateway_config import NativeHTTPTarget

log = structlog.get_logger(__name__)


def _claude_body(payload: dict[str, Any], headers: dict[str, str]) -> bytes:
    # The upstream model and streaming mode belong to the signed URL.
    body = {k: v for k, v in payload.items() if k not in ("model", "stream")}
    if headers.get("anthropic-version", VENDOR_VERSION) != VENDOR_VERSION:
        raise ValueError("Unsupported Anthropic version for Bedrock.")
    if body.get("anthropic_version", BEDROCK_VERSION) != BEDROCK_VERSION:
        raise ValueError("Unsupported Bedrock Anthropic version.")
    body["anthropic_version"] = BEDROCK_VERSION
    if beta := headers.get("anthropic-beta"):
        features = [part.strip() for part in beta.split(",") if part.strip()]
        if "anthropic_beta" in body and body["anthropic_beta"] != features:
            raise ValueError("Conflicting Anthropic beta options.")
        body["anthropic_beta"] = features
    return json.dumps(body, allow_nan=False).encode()


def _signed_request(
    target: NativeHTTPTarget,
    credentials: Credentials,
    body: bytes,
    stream: bool,
) -> httpx.Request:
    region = target.provider_options["region"]
    origin = RUNTIME_ENDPOINT.format(region=region)
    path = INVOKE_STREAM if stream else INVOKE
    url = f"{origin}/model/{quote(target.model, safe='')}/{path}"
    validate_outbound_url(url)
    request = AWSRequest(
        method="POST",
        url=url,
        data=body,
        headers={
            "Content-Type": JSON_MEDIA_TYPE,
            "Accept": EVENT_STREAM if stream else JSON_MEDIA_TYPE,
        },
    )
    SigV4Auth(credentials, BEDROCK, region).add_auth(request)
    # Do not merge cookies, caller headers, profile URLs or worker credentials.
    return httpx.Request("POST", url, content=body, headers=dict(request.headers))


class _ClaudeStream(httpx.AsyncByteStream):
    """Keep ownership of the pooled connection until the consumer closes."""

    def __init__(
        self, upstream: httpx.Response, target_id: str, checks: ReplyChecks
    ) -> None:
        self.upstream = upstream
        self.target_id = target_id
        self.checks = checks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for event in decode_events(
                self.upstream.aiter_bytes(), self.target_id, self.checks
            ):
                yield event
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        await self.upstream.aclose()


async def invoke_bedrock(
    *,
    client: httpx.AsyncClient,
    target: NativeHTTPTarget,
    credentials: Credentials,
    payload: dict[str, Any],
    stream: bool,
    client_headers: dict[str, str] | None,
) -> dict[str, Any] | StreamingUpstream:
    """Make exactly one attempt. The Gateway owns fallback and policy checks."""
    checks = ReplyChecks(payload)
    body = _claude_body(payload, client_headers or {})
    request = await asyncio.to_thread(
        _signed_request, target, credentials, body, stream
    )
    response = await client.send(
        request, stream=stream, follow_redirects=False, auth=None
    )
    if not response.is_success:
        await response.aclose()
        status = response.status_code
        log.info(
            SIGNING_ERROR, target_id=target.id, provider=BEDROCK, status_code=status
        )
        # The coordinator persists failed response bodies. AWS signature errors
        # can echo signed material, so expose only the status for classification.
        safe_request = httpx.Request("POST", request.url)
        raise httpx.HTTPStatusError(
            f"Bedrock Runtime returned HTTP {status}",
            request=safe_request,
            response=httpx.Response(status, request=safe_request, content=b""),
        )
    if stream:
        if response.headers.get("content-type", "").split(";")[0] != EVENT_STREAM:
            await response.aclose()
            raise ValueError("Bedrock did not return an event stream.")
        headers = {"content-type": SSE}
        wrapped = httpx.Response(
            response.status_code,
            headers=headers,
            stream=_ClaudeStream(response, target.id, checks),
        )
        return StreamingUpstream(response.status_code, headers, wrapped, BEDROCK)
    try:
        result = response.json()
    except ValueError:
        raise ValueError("Invalid Bedrock JSON response.") from None
    if (
        not isinstance(result, dict)
        or result.get("type") != "message"
        or result.get("role") != "assistant"
        or not isinstance(result.get("content"), list)
        or not result.get("stop_reason")
    ):
        raise ValueError("Incomplete Bedrock Messages response.")
    usage = result.get("usage", {})
    check_usage(usage, "input_tokens")
    for block in result["content"]:
        checks.block(block)
    checks.finish(result["stop_reason"], usage)
    return result
