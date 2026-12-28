"""
Slack integration — tool implementations.
"""
import httpx
import structlog

log = structlog.get_logger(__name__)

BASE = "https://slack.com/api"


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _ensure_in_channel(token: str, channel: str) -> None:
    """Attempt to join a public channel. Silently skips private channels."""
    try:
        r = httpx.post(
            f"{BASE}/conversations.join",
            headers=_headers(token),
            json={"channel": channel},
            timeout=10,
        )
        d = r.json()
        # method_not_supported_for_channel_type = private channel — can't auto-join
        if not d.get("ok") and d.get("error") not in ("method_not_supported_for_channel_type", "already_in_channel"):
            pass  # non-fatal — postMessage will surface the real error
    except Exception:
        pass


def post_message(token: str, channel: str, text: str, blocks: list | None = None,
                 thread_ts: str | None = None, reply_broadcast: bool = False) -> dict:
    _ensure_in_channel(token, channel)
    payload: dict = {"channel": channel, "text": text}
    if thread_ts:
        payload["thread_ts"] = thread_ts
        if reply_broadcast:
            payload["reply_broadcast"] = True
    if blocks:
        payload["blocks"] = blocks
        # Block Kit messages own their CTA — never let Slack duplicate one of
        # the linked URLs as an unfurl card below the buttons. Also kills the
        # "some links didn't unfurl" warning glyph for auth-gated URLs like
        # /runs/... and /theguard/approvals/...
        payload["unfurl_links"] = False
        payload["unfurl_media"] = False
    r = httpx.post(f"{BASE}/chat.postMessage", headers=_headers(token), json=payload, timeout=15)
    r.raise_for_status()
    d = r.json()
    if not d.get("ok"):
        err = d.get("error", "unknown")
        if err == "not_in_channel":
            raise ValueError(
                f"Slack error: bot is not in {channel}. "
                f"Run /invite @ConductAi in that channel, or use a public channel."
            )
        raise ValueError(f"Slack error: {err}")
    return {"ts": d["ts"], "channel": d["channel"], "text": text}


def post_dm(token: str, user: str, text: str) -> dict:
    # Open DM channel
    r = httpx.post(f"{BASE}/conversations.open", headers=_headers(token), json={"users": user}, timeout=15)
    r.raise_for_status()
    channel_id = r.json()["channel"]["id"]
    return post_message(token=token, channel=channel_id, text=text)


def post_approval_message(token: str, channel: str, text: str, run_id: str, callback_url: str) -> dict:
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Approve"},
                    "style": "primary",
                    "value": f"approve:{run_id}",
                    "action_id": "approve_run",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Reject"},
                    "style": "danger",
                    "value": f"reject:{run_id}",
                    "action_id": "reject_run",
                },
            ],
        },
    ]
    return post_message(token=token, channel=channel, text=text, blocks=blocks)


def update_approval_message(
    token: str, channel: str, ts: str, decision: str, approver: str,
    rule_id: str | None = None,
) -> dict:
    """Replace Approve/Reject buttons with a decision stamp after the user clicks.

    `rule_id` — when present, appended to the stamp so users can tell WHICH
    Guard rule they just cleared (each rule stays its own gate, so a single
    action can produce multiple approval requests)."""
    emoji = "✅" if decision == "approved" else "❌"
    label = "Approved" if decision == "approved" else "Rejected"
    suffix = f" · `{rule_id}`" if rule_id else ""
    text = f"{emoji} *{label}* by @{approver}{suffix}"
    plain = f"{label} by {approver}" + (f" ({rule_id})" if rule_id else "")
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
    ]
    r = httpx.post(
        f"{BASE}/chat.update",
        headers=_headers(token),
        json={"channel": channel, "ts": ts, "blocks": blocks, "text": plain},
        timeout=15,
    )
    d = r.json()
    if not d.get("ok"):
        # Approve/Reject button "does nothing" from user's POV = this
        # chat.update failed but nothing surfaces the reason. Log the
        # Slack error field so ops can classify (missing_scope /
        # not_in_channel / token_revoked / channel_not_found).
        log.warning(
            "slack.chat_update_failed",
            channel=channel,
            ts=ts,
            error=d.get("error"),
            needed=d.get("needed"),
            provided=d.get("provided"),
        )
    return {"ok": d.get("ok"), "ts": ts, "error": d.get("error")}


TOOL_MAP = {
    "post_message": post_message,
    "post_dm": post_dm,
    "post_approval_message": post_approval_message,
    "update_approval_message": update_approval_message,
}


def execute(action: str, params: dict, credentials: dict) -> dict:
    token = credentials.get("token") or credentials.get("bot_token", "")
    fn = TOOL_MAP.get(action)
    if not fn:
        raise ValueError(f"Unknown Slack action: {action}")
    return fn(token=token, **params)
