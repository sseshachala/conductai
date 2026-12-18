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

import threading
import time
from collections import OrderedDict
from typing import Any

from app.guard.phase_timings_constants import SESSION_SEEN_MAX, SESSION_SEEN_TTL_SECONDS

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


# Per-process cache of DB-confirmed positives only. A session that has a prior
# non-blocked gateway row keeps it (audit rows are append-only), so the answer
# can only flip False -> True. Negatives are never cached: every request of a
# not-yet-seen session still hits the DB and is scanned whole, as before.
_seen_sessions: "OrderedDict[tuple[str, str], float]" = OrderedDict()
_seen_lock = threading.Lock()


def _seen_cached(key: tuple[str, str]) -> bool:
    now = time.monotonic()
    with _seen_lock:
        ts = _seen_sessions.get(key)
        if ts is None:
            return False
        if now - ts >= SESSION_SEEN_TTL_SECONDS:
            del _seen_sessions[key]
            return False
        _seen_sessions.move_to_end(key)
        return True


def _seen_store(key: tuple[str, str]) -> None:
    with _seen_lock:
        _seen_sessions[key] = time.monotonic()
        _seen_sessions.move_to_end(key)
        while len(_seen_sessions) > SESSION_SEEN_MAX:
            _seen_sessions.popitem(last=False)


def reset_seen_sessions() -> None:
    with _seen_lock:
        _seen_sessions.clear()


def session_has_prior_gateway_request(db, workspace_id: str, session_id: str | None) -> bool:
    """True when an earlier non-blocked gateway row exists for this session.

    Blocked rows do not count, so a refused first request cannot be retried
    past the whole-body check.
    """
    if not session_id:
        return False
    key = (str(workspace_id), session_id)
    if _seen_cached(key):
        return True
    found = _session_row_exists(db, workspace_id, session_id)
    if found:
        _seen_store(key)
    return found


def _session_row_exists(db, workspace_id: str, session_id: str) -> bool:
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
