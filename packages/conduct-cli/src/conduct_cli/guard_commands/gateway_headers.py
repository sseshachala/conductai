"""Origin headers (device, hostname, OS) on gateway model requests.

Claude Code: a managed block in ~/.conduct/env (or env.ps1) merges the
headers into ANTHROPIC_CUSTOM_HEADERS at source time. Other header lines
the user set are kept; only Conduct's own origin lines are replaced, so
re-sourcing is idempotent. When Claude Code is removed the block becomes
strip-only: it deletes Conduct's lines and leaves the rest.

Codex: static ``http_headers`` on the managed ``conduct`` model provider.
"""
from __future__ import annotations

import re
import shlex

from conduct_cli import origin_constants as C
from conduct_cli.event_origin import gateway_headers

_NAMES = "|".join(name[len("x-conductai-"):] for name in C.ORIGIN_HEADERS)
# Case-insensitive at the use sites (grep -i, PowerShell -notmatch).
_OWN_LINE = rf"^x-conductai-({_NAMES})[[:space:]]*:"
_OWN_LINE_PS = rf"^x-conductai-({_NAMES})\s*:"
_BLOCK = re.compile(re.escape(C.BLOCK_BEGIN) + r".*?" + re.escape(C.BLOCK_END), re.S)


def header_text(headers: dict[str, str]) -> str:
    return "\n".join(f"{name}: {value}" for name, value in headers.items())


def _posix(headers: dict[str, str] | None) -> list[str]:
    var = C.CLAUDE_HEADERS_ENV
    lines = [
        C.BLOCK_BEGIN,
        f"_conduct_prev=$(printf '%s\\n' \"${{{var}-}}\" | {{ grep -Eiv '{_OWN_LINE}' || :; }} | sed '/^$/d')",
    ]
    if headers:
        lines += [
            f"_conduct_origin={shlex.quote(header_text(headers))}",
            # The quoted string spans two lines: a literal newline joins them.
            f'if [ -n "$_conduct_prev" ]; then export {var}="$_conduct_prev',
            f'$_conduct_origin"; else export {var}="$_conduct_origin"; fi',
            "unset _conduct_prev _conduct_origin",
        ]
    else:
        lines += [
            f'if [ -n "$_conduct_prev" ]; then export {var}="$_conduct_prev"; else unset {var}; fi',
            "unset _conduct_prev",
        ]
    return lines + [C.BLOCK_END]


def _powershell(headers: dict[str, str] | None) -> list[str]:
    var = C.CLAUDE_HEADERS_ENV
    lines = [
        C.BLOCK_BEGIN,
        f'$conductPrev = @(("$env:{var}" -split "`r?`n") | Where-Object {{ $_ -and $_ -notmatch \'{_OWN_LINE_PS}\' }})',
    ]
    if headers:
        quoted = ", ".join("'" + f"{name}: {value}".replace("'", "''") + "'" for name, value in headers.items())
        lines.append(f'$env:{var} = (@($conductPrev) + @({quoted})) -join "`n"')
    else:
        lines.append(f'if ($conductPrev.Count) {{ $env:{var} = $conductPrev -join "`n" }} '
                     f'else {{ Remove-Item Env:{var} -ErrorAction SilentlyContinue }}')
    return lines + ["Remove-Variable conductPrev -ErrorAction SilentlyContinue", C.BLOCK_END]


def claude_env_lines(*, windows: bool = False, enabled: bool = True) -> list[str]:
    """Managed env-file block. ``enabled=False`` only strips Conduct's lines."""
    headers = gateway_headers() if enabled else None
    return _powershell(headers) if windows else _posix(headers)


def disable_claude_block(content: str, *, windows: bool = False) -> str:
    """Swap an existing managed block for its strip-only form."""
    replacement = "\n".join(claude_env_lines(windows=windows, enabled=False))
    return _BLOCK.sub(lambda _match: replacement, content)


def codex_http_headers() -> dict[str, str]:
    return gateway_headers()
