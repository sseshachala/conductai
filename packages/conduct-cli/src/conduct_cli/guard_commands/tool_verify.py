"""`conduct guard tool verify`: configured, observed and verified, reported separately (#2696).

- configured: Conduct-managed entries exist in the client's files (local read only).
- observed:   the API recorded installation-linked hook activity (not a canary).
- verified:   a harmless allow and a canary block ran through the installed hook,
              and the API recorded both for this installation and user.

Only ``verified`` may be called enforcement, and only for that time and installation.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

from . import verify_constants as C

LOG = logging.getLogger("conduct_cli.guard.verify")


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def configured_state(tool, project=None, config=None):
    from .inventory import collect, verify_gateway
    report = collect(config_only=True, project=project)
    agents = [item for item in report["agents"] if item["framework"] == tool]
    if not agents:
        return {"state": "not_installed", "proves": C.PROOF_CONFIGURED}
    evidence = agents[0]["evidence"]
    if evidence.get("config_unreadable"):
        return {"state": "unreadable", "proves": C.PROOF_CONFIGURED,
                "detail": "A configuration file could not be read; nothing was changed."}
    if config is not None and evidence.get("gateway_configured"):
        verify_gateway({"agents": agents}, config.get("agent_token", ""), config)
    surfaces = {name: bool(evidence.get(f"{name}_configured")) for name in ("hooks", "mcp", "gateway")}
    state = ("configured" if surfaces["hooks"] else
             "partial" if surfaces["mcp"] or surfaces["gateway"] else "not_configured")
    result = {"state": state, **surfaces, "proves": C.PROOF_CONFIGURED}
    if "gateway_connection_status" in evidence:
        result["gateway_connection_status"] = evidence["gateway_connection_status"]
    return result


def _refreshed(config):
    """Rotate an expired agent credential once, like the hook journal drain does."""
    try:
        from conduct_cli.commands.auth import _refresh_agent_token
        return _refresh_agent_token(expected_config=config)
    except (OSError, ValueError, TimeoutError, urllib.error.URLError):
        return False


def lookup(config, installation, device, session=None, refresh=True):
    """GET the verification evidence. Returns (status, body); never raises."""
    from conduct_cli.deployment import api_url
    query = {"workspace_id": config.get("workspace_id", ""), "installation_id": installation,
             "device_id": device}
    if session:
        query["session"] = session
    url = f"{api_url(config).rstrip('/')}{C.EVIDENCE_PATH}?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {config.get('agent_token', '')}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=C.API_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read(1_000_001) or b"{}")
        return ("ok", body) if isinstance(body, dict) else ("error", {})
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 401 and refresh and _refreshed(config):
            from .shared import _load_guard_config
            config.update(_load_guard_config())
            return lookup(config, installation, device, session, refresh=False)
        status = {401: "denied", 403: "denied", 404: "unsupported"}.get(error.code, "error")
        return status, {"http_status": error.code}
    except (urllib.error.URLError, OSError, TimeoutError):
        return "offline", {}
    except ValueError:
        return "error", {}


def observed_state(status, body, now=None):
    if status != "ok":
        return {"state": status, "proves": C.PROOF_OBSERVED}
    installation = body.get("installation") or {}
    seen = installation.get("hook_observed_at")
    if not seen:
        return {"state": "not_observed", "proves": C.PROOF_OBSERVED}
    try:
        at = datetime.fromisoformat(seen.replace("Z", "+00:00"))
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    except ValueError:
        return {"state": "error", "proves": C.PROOF_OBSERVED}
    fresh = (now or _now()) - at <= timedelta(days=C.OBSERVED_FRESH_DAYS)
    return {"state": "observed" if fresh else "stale", "last_observed_at": seen,
            "event_id": installation.get("hook_event_id"), "proves": C.PROOF_OBSERVED}


def _local_policy():
    """(version, has canary rule) of the signed policy the hook evaluates."""
    from conduct_cli.hooks.base import active_policy_path
    try:
        policy = json.loads(active_policy_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, False
    rules = policy.get("rules", []) if isinstance(policy, dict) else []
    return policy.get("version"), any(isinstance(r, dict) and r.get("rule_id", r.get("id")) == C.CANARY_RULE_ID
                                      for r in rules)


def _not_run(state, reason):
    return {"state": state, "reason": reason, "proves": None}


def _await_events(config, installation, device, session, wait):
    deadline = time.monotonic() + wait
    while True:
        status, body = lookup(config, installation, device, session)
        events = ((body.get("verification") or {}).get("events") or []) if status == "ok" else []
        mine = [e for e in events if e.get("installation_matched")]
        if {"allowed", "blocked"} <= {e.get("decision") for e in mine}:
            return status, mine
        if status in ("denied", "unsupported") or time.monotonic() >= deadline:
            return status, mine
        time.sleep(C.POLL_INTERVAL_SECONDS)


def verified_state(tool, config, installation, device, configured, api_status, run, wait):
    from . import tool_canary
    if not run:
        return _not_run("not_run", "Canary skipped (--no-canary).")
    if tool not in C.CANARY_HOOKS:
        return _not_run("unsupported", f"{tool} has no supported pre-tool hook for a canary.")
    if api_status != "ok":
        return _not_run("not_run", {
            "denied": "The API denied the evidence lookup; sign in again (`conduct login`) or ask an admin for guard.activity.view_own.",
            "unsupported": f"The API does not support verification evidence yet; upgrade the Conduct API (conduct-base >= {C.MIN_BASE_PACK}).",
            "offline": "The API is unreachable; no canary was run, so nothing is queued for later.",
        }.get(api_status, "The evidence lookup failed; no canary was run."))
    argv = tool_canary.hook_argv(tool)
    if not configured.get("hooks") or not argv:
        return _not_run("not_run", f"No Conduct-managed pre-tool hook is configured; run `conduct guard tool setup --tool {tool}`.")
    policy_version, has_canary = _local_policy()
    if not has_canary:
        return _not_run("unsupported", f"The synced policy has no `{C.CANARY_RULE_ID}` rule; run `conduct guard sync` "
                        f"(requires conduct-base >= {C.MIN_BASE_PACK}, and the rule must not be disabled).")
    session = tool_canary.new_session()
    started = _now()
    local = tool_canary.run_canaries(tool, argv, session)
    result = {"session": session, "started_at": _iso(started), "policy_version": policy_version,
              "local": local, "proves": None}
    if not all(item["passed"] for item in local.values()):
        failed = [kind for kind, item in local.items() if not item["passed"]]
        result.update(state="failed", reason=(
            f"The installed hook returned an unexpected decision for: {', '.join(failed)}. "
            "Advisory mode, a disabled rule or a broken hook interpreter can cause this."))
        return result
    status, events = _await_events(config, installation, device, session, wait)
    result["events"] = events
    blocked = next((e for e in events if e.get("decision") == "blocked"), None)
    allowed = next((e for e in events if e.get("decision") == "allowed"), None)
    if not (blocked and allowed):
        result.update(state="unconfirmed", reason=(
            "The hook enforced locally, but the API had not recorded both canary events for this "
            f"installation within {wait}s (status: {status}). Re-run verify; queued events upload when online."))
        return result
    verified_at = _now()
    result.update(state="verified", verified_at=_iso(verified_at), rule_id=blocked.get("rule_id"),
                  policy_hash=blocked.get("policy_hash"))
    result["proves"] = C.PROOF_VERIFIED.format(
        at=_iso(verified_at), tool=tool, allow_event=allowed.get("id"), block_event=blocked.get("id"),
        rule=blocked.get("rule_id"), policy_hash=blocked.get("policy_hash") or "unknown",
        policy_version=policy_version or "unknown")
    return result


def record_path(tool):
    return Path.home() / ".conduct" / C.RECORD_DIR / f"{tool}.json"


def save(report):
    from conduct_cli.tool_config import edit_document
    path = record_path(report["tool"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with edit_document(path) as document:
        document.clear()
        document.update(report)
    return path


def verify(tool, config, project=None, run=True, wait=C.DEFAULT_WAIT_SECONDS):
    from .inventory import device_id, installation_id
    wait = max(0, min(int(wait), C.MAX_WAIT_SECONDS))
    installation, device = installation_id(tool), device_id()
    configured = configured_state(tool, project, config)
    status, body = lookup(config, installation, device) if installation else ("error", {})
    observed = observed_state(status, body)
    verified = verified_state(tool, config, installation, device, configured, status, run, wait)
    report = {"schema_version": C.SCHEMA_VERSION, "tool": tool, "installation_id": installation,
              "device_id": device, "checked_at": _iso(_now()), "configured": configured,
              "observed": observed, "verified": verified,
              "enforcement_verified": verified["state"] == "verified"}
    report["record_path"] = str(save(report))
    LOG.info("guard.tool_verify.completed", extra={
        "tool": tool, "configured": configured["state"], "observed": observed["state"],
        "verified": verified["state"]})
    return report
