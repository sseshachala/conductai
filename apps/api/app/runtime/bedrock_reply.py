"""Checks common to Claude responses and reconstructed Bedrock stream blocks."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.protocols import Validator
from referencing import Registry
from referencing.exceptions import Unresolvable


def check_usage(usage: dict[str, Any], key: str) -> None:
    count = usage.get(key) if isinstance(usage, dict) else None
    if type(count) is not int or count < 0:
        raise ValueError("Missing or invalid Bedrock token usage.")


class ReplyChecks:
    """Validate each proposed tool against the tools of this request only."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.calls: set[str] = set()
        self.schemas: dict[str, Validator] = {}
        for tool in payload.get("tools", []):
            name = tool.get("name")
            schema = tool.get("input_schema")
            if not name or name in self.schemas or not isinstance(schema, dict):
                raise ValueError("Expected unique client tools with input_schema.")
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError:
                raise ValueError("Invalid Bedrock tool schema.") from None
            # An empty registry permits local references without fetching remote schemas.
            self.schemas[name] = Draft202012Validator(schema, registry=Registry())

    def block(self, block: dict[str, Any]) -> None:
        if not isinstance(block, dict) or not block.get("type"):
            raise ValueError("Invalid Claude content block.")
        if block["type"] == "server_tool_use":
            raise ValueError("Only client tools are supported on Bedrock.")
        if block["type"] != "tool_use":
            return
        call_id, name, args = block.get("id"), block.get("name"), block.get("input")
        if not isinstance(call_id, str) or not call_id.strip() or call_id in self.calls:
            raise ValueError("Missing or duplicate Bedrock tool ID.")
        if not isinstance(name, str) or name not in self.schemas:
            raise ValueError("Undeclared Bedrock tool.")
        try:
            valid = isinstance(args, dict) and self.schemas[name].is_valid(args)
        except (Unresolvable, RecursionError):
            valid = False
        if not valid:
            raise ValueError("Invalid Bedrock tool arguments.")
        self.calls.add(call_id)

    def finish(self, reason: str, usage: dict[str, Any]) -> None:
        check_usage(usage, "output_tokens")
        if not reason or (reason == "tool_use") != bool(self.calls):
            raise ValueError("Inconsistent Bedrock stop reason.")
