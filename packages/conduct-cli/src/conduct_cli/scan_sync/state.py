"""Local consent and sync state. Holds no credentials, only identifiers and timestamps."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .constants import FIELDS_VERSION, STALE_AFTER_HOURS, STATE_FILENAME, STATE_VERSION


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def state_path() -> Path:
    return Path.home() / ".conduct" / STATE_FILENAME


def load() -> dict:
    try:
        data = json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {"version": STATE_VERSION}
    return data if isinstance(data, dict) else {"version": STATE_VERSION}


def save(data: dict) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = STATE_VERSION
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def consented_workspace(data: dict) -> str | None:
    """Consent covers one workspace and one disclosed field list."""
    consent = data.get("consent")
    if not isinstance(consent, dict) or consent.get("fields_version") != FIELDS_VERSION:
        return None
    workspace = consent.get("workspace_id")
    return workspace if isinstance(workspace, str) and workspace else None


def grant(data: dict, workspace_id: str) -> None:
    if data.get("snapshot_workspace") != workspace_id:
        data.pop("snapshot", None)  # drift is measured per workspace
    data["consent"] = {"workspace_id": workspace_id, "granted_at": iso(now()), "fields_version": FIELDS_VERSION}
    data.pop("withdrawn_at", None)


def withdraw(data: dict) -> str | None:
    previous = consented_workspace(data)
    data["consent"] = None
    data["withdrawn_at"] = iso(now())
    return previous


def _remember_workspace(data: dict, workspace_id: str) -> None:
    """Workspaces that may still hold this machine's synced inventory."""
    known = [w for w in data.get("synced_workspaces", []) if isinstance(w, str)]
    if workspace_id not in known:
        known.append(workspace_id)
    data["synced_workspaces"] = known


def forget_workspace(data: dict, workspace_id: str) -> None:
    data["synced_workspaces"] = [w for w in data.get("synced_workspaces", []) if w != workspace_id]


def record_failure(data: dict, error: str) -> None:
    stamp = iso(now())
    data["last_attempt_at"] = stamp
    data["last_error"] = error
    data["consecutive_failures"] = int(data.get("consecutive_failures", 0)) + 1
    data.setdefault("pending_since", stamp)


def record_success(data: dict, workspace_id: str, current: dict, change: dict | None) -> dict:
    stamp = iso(now())
    recovered = {"failed_attempts": int(data.get("consecutive_failures", 0)), "pending_since": data.get("pending_since")}
    data.update(last_attempt_at=stamp, last_success_at=stamp, consecutive_failures=0,
                snapshot=current, snapshot_workspace=workspace_id, last_drift=change)
    data.pop("last_error", None)
    data.pop("pending_since", None)
    _remember_workspace(data, workspace_id)
    return recovered if recovered["failed_attempts"] else {}


def freshness(data: dict) -> str:
    try:
        last = datetime.fromisoformat(data["last_success_at"])
    except (KeyError, TypeError, ValueError):
        return "never_synced"
    return "fresh" if now() - last <= timedelta(hours=STALE_AFTER_HOURS) else "stale"
