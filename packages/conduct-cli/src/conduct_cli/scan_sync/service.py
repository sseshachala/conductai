"""Opt-in sync over the shared inventory collector and the existing discovery ingest API."""

from __future__ import annotations

import os
import signal
import time
import urllib.request
import uuid
from collections.abc import Callable

from . import payload as _payload
from . import state as _state
from .constants import DEVICE_PATH, SCAN_PATH
from .transport import SyncError, request


def account() -> tuple[str, str, str]:
    """(api_url, workspace_id, token) from conduct login; no network."""
    from conduct_cli.deployment import api_url
    from conduct_cli.guard_commands import shared

    config = shared._load_guard_config()
    workspace = config.get("workspace_id") or config.get("workspace") or ""
    token = config.get("agent_token") or ""
    if not workspace or not token:
        raise SyncError("not_signed_in")
    try:
        return api_url(config), str(workspace), token
    except ValueError:
        raise SyncError("invalid_server") from None


def consented_to_current_workspace() -> bool:
    try:
        _base, workspace, _token = account()
    except SyncError:
        return False
    return _state.consented_workspace(_state.load()) == workspace


def collect_payload(trigger: str) -> dict:
    from conduct_cli.guard_commands.inventory import collect, device_id

    try:
        report = collect()
    except Exception:  # noqa: BLE001 — never upload partial internals; report a fixed failure code
        report = {"device_id": device_id(), "agents": [], "status": "failed", "errors": ["scan_failed"]}
    return _payload.sanitize(report, trigger)


def sync_once(
    trigger: str,
    *,
    opener: Callable = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    base, workspace, token = account()
    data = _state.load()
    consented = _state.consented_workspace(data)
    if consented is None:
        raise SyncError("consent_required")
    if consented != workspace:
        raise SyncError("workspace_changed")
    body = collect_payload(trigger)
    current = _payload.snapshot(body)
    # A partial scan can miss installations; only a complete scan is compared or becomes the baseline.
    complete = body["status"] == "complete"
    change = _payload.drift(data.get("snapshot"), current) if complete else None
    if change is not None:
        body["drift"] = change
    body["sync_id"] = str(uuid.uuid4())  # reused across retries so a replay is not a second scan
    try:
        result = request("POST", base + SCAN_PATH, token, body, opener=opener, sleep=sleep)
    except SyncError as error:
        _state.record_failure(data, error.code)
        _state.save(data)
        raise
    recovered = _state.record_success(
        data, workspace, current if complete else data.get("snapshot", current), change
    )
    _state.save(data)
    return {
        "workspace_id": workspace,
        "installations": len(body["agents"]),
        "status": body["status"],
        "drift": change,
        "recovered": recovered,
        "replayed": result.get("replayed") is True,
    }


def grant(workspace_id: str) -> None:
    data = _state.load()
    _state.grant(data, workspace_id)
    _state.save(data)


def stop_monitor() -> int | None:
    from conduct_cli.guard_commands import watch

    running, pid = watch._is_watch_running()
    if not running:
        return None
    os.kill(pid, signal.SIGTERM)
    watch._WATCH_PID.unlink(missing_ok=True)
    return pid


def withdraw() -> tuple[str | None, int | None]:
    """Stop uploads locally. Needs no account or network."""
    pid = stop_monitor()
    data = _state.load()
    previous = _state.withdraw(data)
    _state.save(data)
    return previous, pid


def forget(
    *,
    opener: Callable = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Withdraw consent first, then delete this machine's inventory in the selected workspace."""
    from conduct_cli.guard_commands.inventory import device_id

    withdraw()
    base, workspace, token = account()
    result = request(
        "DELETE", base + DEVICE_PATH.format(device_id=device_id()), token, opener=opener, sleep=sleep
    )
    data = _state.load()
    _state.forget_workspace(data, workspace)
    data.pop("snapshot", None)
    data.pop("last_drift", None)
    _state.save(data)
    return {
        "workspace_id": workspace,
        "deleted_findings": int(result.get("deleted_findings", 0) or 0),
        "deleted_scans": int(result.get("deleted_scans", 0) or 0),
        "other_workspaces": data.get("synced_workspaces", []),
    }
