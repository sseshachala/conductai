"""conduct scan sync: explicit, consented upload of sanitized inventory metadata."""

from __future__ import annotations

import argparse
import json
import sys
from types import SimpleNamespace

from . import service
from . import state as _state
from .constants import (
    ENFORCEMENT_NOTE,
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    NOT_SYNCED,
    RETENTION_DAYS,
    SYNCED_FIELDS,
    TRIGGER_CLI,
)
from .transport import SyncError

MESSAGES = {
    "not_signed_in": "Not signed in to a workspace. Run: conduct login --no-sync, then conduct switch <workspace>.",
    "invalid_server": "The configured server URL is not valid. Run: conduct login.",
    "consent_required": "Sync is off. Review the fields above, then run: conduct scan sync --yes",
    "workspace_changed": (
        "The selected workspace changed since you agreed to sync. Run conduct scan sync again to agree for "
        "the current workspace. The previous workspace keeps this machine's data until you switch back and "
        f"run conduct scan sync --forget, or until it expires after {RETENTION_DAYS} days without updates."
    ),
    "offline": "Could not reach the server after bounded retries. Local results are unaffected; the next sync catches up.",
    "not_authorized": "The server rejected the credential or permission. Run: conduct login.",
    "endpoint_unavailable": "The server does not support this request yet. Upgrade the server or the CLI.",
    "rejected_payload": "The server rejected the metadata format. Upgrade the CLI.",
    "server_error": "The server failed after bounded retries. The next sync retries.",
    "request_rejected": "The server rejected the request.",
}


# Failures the background monitor recovers from on a later cycle.
RECOVERABLE = frozenset({"offline", "server_error"})


class SyncParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(EXIT_USAGE, "Invalid sync arguments. Run conduct scan sync --help.\n")


def disclosure() -> list[str]:
    lines = ["Conduct scan sync sends only these fields to the selected workspace:"]
    lines += [f"  {name}: {description}" for name, description in SYNCED_FIELDS]
    lines += ["Never sent:", *(f"  {item}" for item in NOT_SYNCED), ENFORCEMENT_NOTE]
    return lines


def _parser() -> SyncParser:
    parser = SyncParser(
        prog="conduct scan sync",
        description="Opt in to send sanitized configuration metadata to your selected workspace. "
        "conduct scan itself never uses the network.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preview", action="store_true", help="Show the fields and the exact payload; send nothing")
    action.add_argument("--status", action="store_true", help="Show consent, workspace, freshness and drift; send nothing")
    action.add_argument("--monitor", action="store_true", help="Sync now, then keep syncing every 15 minutes in the background")
    action.add_argument("--stop", action="store_true", help="Withdraw consent and stop background monitoring; send nothing")
    action.add_argument("--forget", action="store_true",
                        help="Withdraw consent, stop monitoring and delete this machine's data from the selected workspace")
    parser.add_argument("--yes", action="store_true", help="Agree to send the listed fields to the selected workspace")
    return parser


def _fail(error: SyncError) -> int:
    print(MESSAGES.get(error.code, "Sync failed."), file=sys.stderr)
    return EXIT_FAILED


def _confirm(workspace: str, assume_yes: bool) -> bool:
    print("\n".join(disclosure()))
    print(f"Selected workspace: {workspace}")
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    return input("Send this metadata to the selected workspace? [y/N] ").strip().lower() in ("y", "yes")


def _status() -> int:
    data = _state.load()
    workspace = _state.consented_workspace(data)
    print(f"Sync: {'on for workspace ' + workspace if workspace else 'off'}")
    from conduct_cli.guard_commands import watch

    running, _pid = watch._is_watch_running()
    print(f"Monitoring: {'running' if running else 'not running'}")
    print(f"Freshness: {_state.freshness(data).replace('_', ' ')}")
    for key, label in (("last_success_at", "Last successful sync"), ("pending_since", "Unsynced changes since")):
        if data.get(key):
            print(f"{label}: {data[key]}")
    if data.get("last_error"):
        print(f"Last error: {data['last_error']} ({data.get('consecutive_failures', 0)} consecutive)")
    if isinstance(data.get("last_drift"), dict):
        print("Drift at last sync: " + _drift_text(data["last_drift"]))
    others = [w for w in data.get("synced_workspaces", []) if w != workspace]
    if others:
        print("Workspaces that may still hold this machine's data: " + ", ".join(others))
    print(ENFORCEMENT_NOTE)
    return EXIT_OK


def _drift_text(change: dict) -> str:
    return f"{change['added']} added, {change['removed']} removed, {change['changed']} changed"


def _report(result: dict) -> None:
    print(f"Synced {result['installations']} installations ({result['status']}) to workspace {result['workspace_id']}.")
    if result["drift"] is None:
        print("Drift: baseline recorded (first complete sync).")
    else:
        print("Drift since last sync: " + _drift_text(result["drift"]))
    if result["recovered"]:
        print(f"Recovered after {result['recovered']['failed_attempts']} failed attempts "
              f"(pending since {result['recovered']['pending_since']}).")
    print(ENFORCEMENT_NOTE)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.preview:
        print("\n".join(disclosure()))
        print("Payload that would be sent now:")
        print(json.dumps(service.collect_payload(TRIGGER_CLI), indent=2))
        return EXIT_OK
    if args.status:
        return _status()
    if args.stop:
        previous, pid = service.withdraw()
        print("Sync consent withdrawn; nothing more will be sent." + (f" Monitoring stopped (pid {pid})." if pid else ""))
        if previous in _state.load().get("synced_workspaces", []):
            print(f"Data already in workspace {previous} stays until you run conduct scan sync --forget "
                  f"or it expires after {RETENTION_DAYS} days without updates.")
        return EXIT_OK
    try:
        if args.forget:
            result = service.forget()
            print(f"Consent withdrawn. Deleted {result['deleted_findings']} findings and {result['deleted_scans']} "
                  f"scan records for this machine from workspace {result['workspace_id']}.")
            if result["other_workspaces"]:
                print("Other workspaces may still hold this machine's data; switch to each and run --forget: "
                      + ", ".join(result["other_workspaces"]))
            return EXIT_OK
        _base, workspace, _token = service.account()
        consented = _state.consented_workspace(_state.load())
        if consented != workspace or args.yes:
            if not _confirm(workspace, args.yes):
                return _fail(SyncError("workspace_changed" if consented else "consent_required"))
            service.grant(workspace)
        _report(service.sync_once(TRIGGER_CLI))
    except SyncError as error:
        if not (args.monitor and error.code in RECOVERABLE):
            return _fail(error)
        _fail(error)  # consent is recorded; the background loop retries when the server is reachable
    if args.monitor:
        from conduct_cli.guard_commands.watch import cmd_guard_watch

        cmd_guard_watch(SimpleNamespace(status=False, stop=False))
    return EXIT_OK
