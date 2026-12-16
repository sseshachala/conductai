"""Claude Code ``apiKeyHelper``: print the current Conduct gateway token.

Claude Code caches the output for five minutes and runs this again after a
401/403, so a long session follows token refreshes instead of keeping the value
``ANTHROPIC_API_KEY`` had when it started. Prints only the token on stdout.
"""
from __future__ import annotations

import datetime as _dt
import sys

from conduct_cli import hook_runtime_constants as HR


def _expiring(cfg: dict) -> bool:
    raw = cfg.get("token_expires_at") or ""
    if not raw:
        return False
    try:
        expires = _dt.datetime.fromisoformat(raw)
    except ValueError:
        return True
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=_dt.timezone.utc)
    window = _dt.timedelta(seconds=HR.API_KEY_REFRESH_WINDOW_SECONDS)
    return expires <= _dt.datetime.now(_dt.timezone.utc) + window


def main() -> int:
    from conduct_cli.hooks import base
    cfg = base.load_config()
    if cfg.get("refresh_token") and _expiring(cfg):
        from conduct_cli.commands.auth import _refresh_agent_token
        _refresh_agent_token(cfg)  # locked, single rotation across callers
        cfg = base.load_config()
    token = cfg.get("agent_token") or ""
    if not token:
        sys.stderr.write(HR.API_KEY_HELPER_NO_TOKEN_MESSAGE)
        return 1
    sys.stdout.write(token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
