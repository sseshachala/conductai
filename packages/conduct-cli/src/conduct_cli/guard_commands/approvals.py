"""Guard CLI: `conduct guard approvals list|approve|reject|revoke` (#1140, #2687).

List shows the full lifecycle (pending, approved, used, rejected, revoked,
expired). Revoke calls ``POST /guard/approvals/{id}/revoke`` and explains
each refusal: not found, already decided or used, or missing approver rights.
Output is plain ASCII so it renders on Windows consoles.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from conduct_cli import approval_constants as AC

from . import shared as _guard_shared

_STATE_COLORS = {
    "pending": "YELLOW", "approved": "GREEN", "used": "BLUE",
    "rejected": "RED", "revoked": "RED", "expired": "GRAY",
}


def _approvals_request(method: str, url: str, body=None, token=None) -> tuple[int, object]:
    """Return ``(http_status, json_body)``; status 0 means the API was unreachable."""
    token = token or _guard_shared._default_agent_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=AC.APPROVALS_HTTP_TIMEOUT_SEC) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"detail": raw or exc.reason}
        return exc.code, payload
    except (urllib.error.URLError, OSError, ValueError):
        return 0, {"detail": "Could not reach the Conduct API. Check your connection."}


def _detail(payload) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if detail is not None:
            return json.dumps(detail)
    return ""


def _approval_state(item: dict) -> str:
    """Lifecycle label; derived locally when talking to an older API."""
    if item.get("state"):
        return str(item["state"])
    status = str(item.get("status") or "?")
    if status == "approved" and item.get("consumed_at"):
        return "used"
    return "expired" if status == "timed_out" else status


def _fail(message: str) -> None:
    print(f"{_guard_shared.RED}{message}{_guard_shared.RESET}", file=sys.stderr)
    sys.exit(1)


def _explain_error(status: int, payload, *, action: str, request_id: str | None = None) -> None:
    detail = _detail(payload)
    if status == 0:
        _fail(detail)
    if status == 401:
        _fail("Not authenticated. Run: conduct login")
    if status == 403:
        _fail(f"Permission denied: {action} needs approver rights "
              f"({AC.APPROVER_PERMISSION}; admin or security role). "
              "Ask a workspace admin or security reviewer.")
    if status == 404 and request_id:
        _fail(f"Approval request {request_id} was not found in this workspace.")
    if status == 409 and request_id:
        _fail(f"Cannot revoke {request_id}: {detail or 'it is no longer pending or approved-unused'} "
              "Only pending requests and approved requests that were not used yet can be revoked.")
    _fail(f"HTTP {status}: {detail or 'request failed'}")


def _requester(item: dict) -> str:
    return str(item.get("requester_email") or item.get("requester_actor")
               or item.get("requester_agent_ident") or "-")


def _when(item: dict, state: str) -> str:
    if state == "used":
        return f"used {item.get('consumed_at') or '?'}"
    if state == "revoked":
        who = item.get("revoked_by_email") or "unknown"
        why = item.get("revoked_reason") or "-"
        return f"revoked {item.get('revoked_at') or '?'} by {who}: {why}"
    if state in ("approved", "rejected"):
        return f"{state} by {item.get('decided_by_email') or 'unknown'}"
    if state == "pending":
        return f"expires {item.get('timeout_at') or '?'}"
    return f"expired {item.get('timeout_at') or '?'}"


def _print_list(items: list, status: str) -> None:
    if not items:
        print(f"{_guard_shared.GRAY}No approvals with status={status}.{_guard_shared.RESET}")
        return
    id_w, st_w, rule_w, req_w, surf_w = 37, 9, 24, 28, 16
    print()
    print(f"{_guard_shared.BOLD}{'ID':<{id_w}} {'State':<{st_w}} {'Rule':<{rule_w}} "
          f"{'Requester':<{req_w}} {'Surface':<{surf_w}} Detail{_guard_shared.RESET}")
    print("-" * (id_w + st_w + rule_w + req_w + surf_w + 12))
    for item in items:
        state = _approval_state(item)
        color = getattr(_guard_shared, _STATE_COLORS.get(state, "RESET"), "")
        print(f"{str(item.get('id', '')):<{id_w}} "
              f"{color}{state:<{st_w}}{_guard_shared.RESET} "
              f"{str(item.get('rule_id') or '-')[:rule_w - 1]:<{rule_w}} "
              f"{_requester(item)[:req_w - 1]:<{req_w}} "
              f"{str(item.get('surface') or '-')[:surf_w - 1]:<{surf_w}} "
              f"{_when(item, state)}")


def _cmd_list(args, base_url: str, workspace_id: str, token: str | None) -> None:
    api_status = AC.LIST_STATUS_TO_API.get(args.status, args.status)
    query = urllib.parse.urlencode({"workspace_id": workspace_id, "status": api_status, "limit": args.limit})
    status, payload = _approvals_request("GET", f"{base_url}/guard/approvals?{query}", token=token)
    if status != 200:
        _explain_error(status, payload, action="listing approvals")
    items = payload.get("items", []) if isinstance(payload, dict) else []
    if getattr(args, "json", False):
        for item in items:
            item.setdefault("state", _approval_state(item))
        print(json.dumps(items, indent=2, sort_keys=True))
        return
    _print_list(items, args.status)


def _cmd_revoke(args, base_url: str, workspace_id: str, token: str | None) -> None:
    reason = (args.reason or "").strip() or AC.DEFAULT_REVOKE_REASON
    if len(reason) > AC.REVOKE_REASON_MAX_CHARS:
        _fail(f"--reason is too long (max {AC.REVOKE_REASON_MAX_CHARS} characters).")
    request_id = urllib.parse.quote(args.request_id, safe="")
    query = urllib.parse.urlencode({"workspace_id": workspace_id})
    url = f"{base_url}/guard/approvals/{request_id}/revoke?{query}"
    status, payload = _approvals_request("POST", url, body={"reason": reason}, token=token)
    if status != 200 or not isinstance(payload, dict):
        _explain_error(status, payload, action="revoking an approval", request_id=args.request_id)
    who = payload.get("revoked_by_email") or "you"
    print(f"{_guard_shared.RED}REVOKED{_guard_shared.RESET} {payload.get('id', args.request_id)}  "
          f"rule={payload.get('rule_id') or '-'}  by {who}  reason: {payload.get('revoked_reason') or reason}")
    print("The approval can no longer be used. The identical action stays denied until the request expires.")


def _cmd_decide(args, base_url: str, workspace_id: str, token: str | None) -> None:
    decision = "approved" if args.approvals_command == "approve" else "rejected"
    body = {"decision": decision}
    if args.reason:
        body["reason"] = args.reason
    url = f"{base_url}/guard/approvals/{args.request_id}/decide?workspace_id={workspace_id}"
    resp = _guard_shared._req("POST", url, body=body, token=token)
    req = resp.get("request") if isinstance(resp, dict) else None
    if not req:
        print(f"{_guard_shared.RED}Decision failed - no response body.{_guard_shared.RESET}")
        sys.exit(1)
    color = _guard_shared.GREEN if decision == "approved" else _guard_shared.RED
    print(f"{color}{decision.upper()}{_guard_shared.RESET} - {req.get('rule_id', '')}  "
          f"by {req.get('decided_by_email', '?')}  "
          f"latency={req.get('latency_ms', '?')}ms  "
          f"run_resumed={resp.get('run_resumed')}")


def cmd_guard_approvals(args, guard_p):
    """List, decide and revoke Guard HITL approval requests."""
    sub = getattr(args, "approvals_command", None)
    handlers = {"list": _cmd_list, "approve": _cmd_decide, "reject": _cmd_decide, "revoke": _cmd_revoke}
    if sub not in handlers:
        guard_p.print_help()
        sys.exit(1)
    cfg = _guard_shared._require_guard_config()
    handlers[sub](args, _guard_shared._api_url(cfg), cfg.get("workspace_id"), cfg.get("agent_token") or None)


def register_approvals_parser(guard_sub) -> None:
    """Attach `guard approvals ...` subcommands."""
    approv_p = guard_sub.add_parser("approvals", help="List, decide and revoke Guard approval requests")
    approv_sub = approv_p.add_subparsers(dest="approvals_command")
    list_p = approv_sub.add_parser("list", help="List approval requests")
    list_p.add_argument("--status", default="pending", choices=list(AC.LIST_STATUSES),
                        help="Filter by lifecycle state (default: pending)")
    list_p.add_argument("--limit", type=int, default=50, help="Max rows (default: 50)")
    list_p.add_argument("--json", action="store_true", help="Print the requests as JSON")
    approve_p = approv_sub.add_parser("approve", help="Approve a pending request by id")
    approve_p.add_argument("request_id", help="Approval request UUID")
    approve_p.add_argument("--reason", default=None, help="Optional decision reason")
    reject_p = approv_sub.add_parser("reject", help="Reject a pending request by id")
    reject_p.add_argument("request_id", help="Approval request UUID")
    reject_p.add_argument("--reason", default=None, help="Optional decision reason")
    revoke_p = approv_sub.add_parser(
        "revoke", help="Revoke a pending, or approved but unused, request (needs approver rights)")
    revoke_p.add_argument("request_id", help="Approval request UUID")
    revoke_p.add_argument("--reason", default=None, help="Why it is revoked (recorded in the audit trail)")
