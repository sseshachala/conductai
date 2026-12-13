"""Hook client for bound, single-use Guard approvals (#2687).

``POST /guard/approvals`` gates the exact call: it consumes an approved
request once, reuses a pending one, or creates one. Surfaces that may wait
(Claude Code, Codex) poll ``POST /guard/approvals/{id}/redeem`` for at most the
server's ``client_wait_sec`` (capped locally); all other surfaces return the
pending decision immediately so the caller can deny with an actionable message.
"""
from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass
from typing import Optional

from conduct_cli import approval_constants as C
from conduct_cli.deployment import api_url as deployment_api_url
from conduct_cli.hooks.base import detect_ai_tool, load_config


@dataclass
class Outcome:
    status: str
    request_id: Optional[str] = None
    url: Optional[str] = None
    expires_at: Optional[str] = None
    reason: Optional[str] = None

    def pending_message(self, message: str) -> str:
        return (
            f"[ConductGuard] APPROVAL PENDING - {message}\n"
            f"  request: {self.request_id}\n"
            f"  decide: {self.url}\n"
            f"  expires: {self.expires_at}\n"
            f"  The action was not executed. {C.RETRY_HINT}"
        )


def surface() -> str:
    label = (detect_ai_tool() or "unknown").strip().lower().replace("_", "-")
    return C.SURFACE_ALIASES.get(label, label)


def local_wait_cap(label: str) -> int:
    return C.CLIENT_MAX_WAIT_SEC.get(label, 0)


def _post(url: str, token: str, workspace_id: str, body: dict, timeout: int) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "X-Workspace-ID": workspace_id},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _outcome(payload: dict) -> Outcome:
    decision = payload.get("decision")
    status = {"proceed": C.APPROVED, "pending": C.PENDING}.get(decision, C.DENIED)
    if status == C.APPROVED and not payload.get("consumed"):
        status = C.DENIED  # never treat an unconsumed approval as permission
    return Outcome(status, payload.get("id"), payload.get("url"),
                   payload.get("expires_at"), payload.get("reason"))


def request_approval(tool_name: str, tool_input: dict, rule_id: str, message: str,
                     session_id: Optional[str], *, on_pending=None) -> Outcome:
    """Gate one approval-required call. Never raises; never fails open."""
    try:
        cfg = load_config()
        workspace_id = cfg.get("workspace_id") or cfg.get("workspace")
        token = cfg.get("agent_token", "")
        if not workspace_id or not token:
            return Outcome(C.UNAVAILABLE, reason="Guard is not configured")
        base = deployment_api_url(cfg)
        label = surface()
        created = _post(f"{base}/guard/approvals?workspace_id={workspace_id}", token, workspace_id, {
            "rule_id": rule_id or "unknown", "rule_message": message, "tool_name": tool_name,
            "tool_input": tool_input, "surface": label, "session_id": session_id,
        }, C.CREATE_TIMEOUT_SEC)
        outcome = _outcome(created)
        if outcome.status != C.PENDING or not outcome.request_id:
            return outcome
        wait = min(int(created.get("client_wait_sec") or 0), local_wait_cap(label))
        if wait <= 0:
            return outcome
        if on_pending is not None:
            on_pending(outcome, wait)
        deadline = time.monotonic() + wait
        redeem = f"{base}/guard/approvals/{outcome.request_id}/redeem?workspace_id={workspace_id}"
        body = {"tool_name": tool_name, "tool_input": tool_input, "surface": label}
        while time.monotonic() + C.POLL_INTERVAL_SEC < deadline:
            time.sleep(C.POLL_INTERVAL_SEC)
            try:
                polled = _outcome(_post(redeem, token, workspace_id, body, C.POLL_TIMEOUT_SEC))
            except (OSError, ValueError):
                continue  # transient; the deadline still bounds the wait
            if polled.status != C.PENDING:
                return polled
        return outcome
    except (OSError, ValueError, TypeError) as exc:
        return Outcome(C.UNAVAILABLE, reason=type(exc).__name__)
