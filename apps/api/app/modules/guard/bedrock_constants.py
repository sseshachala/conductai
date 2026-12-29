"""Claude Messages on the commercial Bedrock Runtime endpoints."""

import re
from functools import cache

BEDROCK = "bedrock"
MESSAGES = "anthropic_messages"
JSON_MEDIA_TYPE = "application/json"
INVOKE = "invoke"
INVOKE_STREAM = "invoke-with-response-stream"
SIGNING_ERROR = "gateway.v2.bedrock.upstream_error"
STREAM_ERROR = "gateway.v2.bedrock.invalid_stream"
BEDROCK_VERSION = "bedrock-2023-05-31"
BEDROCK_MODEL = re.compile(
    r"(?:(?:us|eu|apac|global|au|jp|ca)\.)?anthropic\.claude-[a-z0-9][a-z0-9.:-]*"
)
VENDOR_VERSION = "2023-06-01"
ACCESS_KEY = "AWS_ACCESS_KEY_ID"
SECRET_KEY = "AWS_SECRET_ACCESS_KEY"
SESSION_TOKEN = "AWS_SESSION_TOKEN"
RUNTIME_ENDPOINT = "https://bedrock-runtime.{region}.amazonaws.com"
EVENT_STREAM = "application/vnd.amazon.eventstream"
SSE = "text/event-stream"
STREAM_EVENTS = frozenset(
    {
        "message_start",
        "content_block_start",
        "content_block_delta",
        "content_block_stop",
        "message_delta",
        "message_stop",
        "ping",
    }
)


@cache
def bedrock_regions() -> frozenset[str]:
    """Read the SDK's local Bedrock region table without resolving credentials."""
    from botocore.loaders import Loader
    from botocore.regions import EndpointResolver

    resolver = EndpointResolver(Loader().load_data("endpoints"))
    return frozenset(resolver.get_available_endpoints(BEDROCK, partition_name="aws"))
