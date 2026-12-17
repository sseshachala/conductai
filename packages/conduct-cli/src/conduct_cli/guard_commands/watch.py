"""Guard CLI: watch."""
from __future__ import annotations

from pathlib import Path
import os



_WATCH_PID  = Path.home() / ".conduct" / "watch.pid"


_WATCH_LOG  = Path.home() / ".conduct" / "watch.log"


_WATCH_INTERVAL = 15 * 60


def _is_watch_running():
    """Returns (is_running: bool, pid: int | None)."""
    if not _WATCH_PID.exists():
        return False, None
    try:
        pid = int(_WATCH_PID.read_text().strip())
        os.kill(pid, 0)
        return True, pid
    except (ValueError, ProcessLookupError):
        _WATCH_PID.unlink(missing_ok=True)
        return False, None


def _watch_loop():
    """Background loop: consented sync every 15 min. Invoked as subprocess.

    Each iteration re-reads login config and consent, so a workspace switch or
    a withdrawal stops uploads without restarting the daemon.
    """
    import time
    from conduct_cli.scan_sync.constants import TRIGGER_WATCH
    from conduct_cli.scan_sync.service import sync_once
    from conduct_cli.scan_sync.transport import SyncError

    while True:
        try:
            result = sync_once(TRIGGER_WATCH)
            drift = result["drift"]
            print(f"Synced {result['installations']} installations ({result['status']}); "
                  f"drift: {'baseline' if drift is None else drift}", flush=True)
        except SyncError as error:
            print(f"Sync skipped: {error.code}; previous inventory retained.", flush=True)
        except Exception:  # noqa: BLE001 — the daemon must survive; never log internals
            print("Sync skipped: unexpected_error; previous inventory retained.", flush=True)
        time.sleep(_WATCH_INTERVAL)


def cmd_guard_watch(args):
    """Start/stop/status the background discovery daemon."""
    import signal as _signal

    if getattr(args, "status", False):
        running, pid = _is_watch_running()
        if running:
            print(f"  Guard watch daemon running (pid {pid})")
            log_tail = ""
            if _WATCH_LOG.exists():
                lines = _WATCH_LOG.read_text().splitlines()
                log_tail = "\n".join(lines[-5:])
            if log_tail:
                print(f"  Last log:\n{log_tail}")
        else:
            print("  Guard watch daemon not running. Start with: conduct guard watch")
        return

    if getattr(args, "stop", False):
        running, pid = _is_watch_running()
        if not running:
            print("  Guard watch daemon is not running.")
            return
        os.kill(pid, _signal.SIGTERM)
        _WATCH_PID.unlink(missing_ok=True)
        print(f"  Guard watch daemon stopped (pid {pid}).")
        return

    # Start
    running, pid = _is_watch_running()
    if running:
        print(f"  Guard watch daemon already running (pid {pid}). Stop with: conduct guard watch --stop")
        return

    from conduct_cli.scan_sync.service import consented_to_current_workspace
    if not consented_to_current_workspace():
        print("  Background sync needs your consent for the selected workspace.")
        print("  Review the exact fields and start it with: conduct scan sync --monitor")
        return

    _WATCH_PID.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(_WATCH_LOG, "a")
    import subprocess, sys as _sys
    proc = subprocess.Popen(
        [_sys.executable, "-c",
         "from conduct_cli.guard import _watch_loop; _watch_loop()"],
        start_new_session=True,
        stdout=log_file,
        stderr=log_file,
    )
    _WATCH_PID.write_text(str(proc.pid))
    print(f"  Guard watch daemon started (pid {proc.pid}).")
    print("  Syncs every 15 min to the Discovery page. Configuration observed is not proof of enforcement.")
    print("  Stop with: conduct scan sync --stop (or conduct guard watch --stop)")
