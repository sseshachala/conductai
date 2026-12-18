"""Which part of a replayed conversation is new in this request.

Chat clients resend the whole history on every call. Block/approval rules that
scanned all of it would match forever once matching text entered the history.
They therefore evaluate only the content new in this request.

New content = every message after the last assistant message (the final user
turn, including its tool_result blocks and any trailing OpenAI tool messages).
For the OpenAI Responses API: input items after the last assistant/function_call/
reasoning item. System prompt and ``instructions`` are excluded. ``tools`` stay
so tool_description rules keep working. The first request of a session
(no earlier non-blocked gateway audit row) is evaluated whole, once.
"""
from __future__ import annotations

from typing import Any

_ASSISTANT_ITEM_TYPES = ("function_call", "reasoning", "custom_tool_call")
_DROPPED_KEYS = ("system", "instructions")


def _is_assistant_item(item: Any) -> bool:
    return isinstance(item, dict) and (
        item.get("role") == "assistant" or item.get("type") in _ASSISTANT_ITEM_TYPES
    )


def _trailing(items: list) -> list:
    last = max((i for i, it in enumerate(items) if _is_assistant_item(it)), default=-1)
    return items[last + 1:]


def new_content_body(body: Any) -> Any:
    """Copy of ``body`` limited to this request's new conversation content."""
    if not isinstance(body, dict):
        return body
    out = {k: v for k, v in body.items() if k not in _DROPPED_KEYS}
    if isinstance(body.get("messages"), list):
        out["messages"] = _trailing(body["messages"])
    if isinstance(body.get("input"), list):
        out["input"] = _trailing(body["input"])
    return out


def session_has_prior_gateway_request(db, workspace_id: str, session_id: str | None) -> bool:
    """True when an earlier non-blocked gateway row exists for this session.

    Blocked rows do not count, so a refused first request cannot be retried
    past the whole-body check.
    """
    if not session_id:
        return False
    import uuid

    from app.modules.guard.models import GuardAuditEvent as E

    row = (
        db.query(E.id)
        .filter(
            E.workspace_id == uuid.UUID(str(workspace_id)),
            E.hook_session_id == session_id,
            E.source == "gateway",
            E.decision != "blocked",
        )
        .first()
    )
    return row is not None
