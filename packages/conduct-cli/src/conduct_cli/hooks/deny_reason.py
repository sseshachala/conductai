"""Pass a Guard hook's own deny text to clients that cannot wait (#2687).

Only text the shared hook printed itself (prefixed ``[ConductGuard]``, exit
code 2) is forwarded, so tool output or tracebacks are never echoed.
"""
from __future__ import annotations

from typing import Optional

PREFIX = "[ConductGuard]"
MAX_CHARS = 2000


def from_hook(returncode: int, stdout: Optional[str]) -> Optional[str]:
    text = (stdout or "").strip()
    if returncode != 2 or not text.startswith(PREFIX):
        return None
    return text[:MAX_CHARS]
