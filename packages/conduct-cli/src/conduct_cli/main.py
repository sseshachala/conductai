"""CLI entry point: local scanning never loads authenticated startup or telemetry."""

from __future__ import annotations

import sys


def _scan_arguments(arguments: list[str]) -> list[str] | None:
    """Recognise scan after global options, then reject those options offline."""
    position = 0
    while position < len(arguments):
        option = arguments[position].split("=", 1)[0]
        if option not in ("--server", "--token", "--workspace"):
            break
        position += 1 if "=" in arguments[position] else 2
    if arguments[position : position + 1] == ["scan"]:
        return arguments[:position] + arguments[position + 1 :]
    return None


def _tolerate_unencodable_output() -> None:
    """A console that can't show a symbol (Windows cp1252 and the like) gets '?' instead of a crash."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main() -> None:
    _tolerate_unencodable_output()
    if sys.argv[1:3] == ["mcp", "harden"]:
        from conduct_cli.mcp_hardening import main as harden_main

        raise SystemExit(harden_main(sys.argv[3:]))
    arguments = _scan_arguments(sys.argv[1:])
    if arguments is not None and arguments[:1] == ["sync"]:
        # Only the explicit `scan sync` subcommand may use an account or the network.
        from conduct_cli.scan_sync.cli import main as sync_main

        raise SystemExit(sync_main(arguments[1:]))
    if arguments is not None:
        from conduct_cli.local_scan.cli import main as scan_main

        raise SystemExit(scan_main(arguments))

    from conduct_cli.application import main as application_main

    application_main()


if __name__ == "__main__":
    main()
