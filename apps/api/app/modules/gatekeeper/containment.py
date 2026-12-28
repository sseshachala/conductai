"""Automatic containment: pause the anonymous trial and block signup domains.

State lives in Redis so the API (trial routes) and the worker (gatekeeper)
share it without a deploy. Every action is announced once and carries its
undo command. Run as a module for operators::

    python -m app.modules.gatekeeper.containment status
    python -m app.modules.gatekeeper.containment resume
    python -m app.modules.gatekeeper.containment unblock example.com
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from typing import Any

import structlog

from app.core.config import settings
from app.modules.gatekeeper import phase1_constants as P1
from app.modules.gatekeeper import response_constants as C
from app.modules.gatekeeper.types import Finding

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Action:
    kind: str       # C.ACTION_PAUSE or C.ACTION_BLOCK
    target: str     # "anonymous_trial" or the domain
    reason: str     # rule id that triggered it
    undo: str


def _s(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def _clean_domain(d: Any) -> str | None:
    d = _s(d).strip().lower().lstrip("@").rstrip(".")
    if not d or "." not in d or len(d) > C.DOMAIN_MAX_CHARS or any(c.isspace() or c in "/@:" for c in d):
        return None
    return None if d in P1.DOMAIN_REPEAT_ALLOWLIST else d


def _domains(f: Finding) -> list[str]:
    ev = f.evidence or {}
    raw = ([ev["domain"]] if ev.get("domain") else []) + list(ev.get("domains") or [])
    return [d for d in (_clean_domain(x) for x in raw) if d]


def _first(redis: Any, key: str) -> bool:
    return bool(redis.set(f"{C.REDIS_ACTION_PREFIX}:{key}", "1", nx=True,
                          ex=settings.gatekeeper_containment_pause_seconds))


def apply(redis: Any, findings: list[Finding]) -> list[Action]:
    """Apply containment for this pass's findings; return only actions not announced before."""
    if redis is None or not settings.gatekeeper_containment_enabled:
        return []
    actions: list[Action] = []
    try:
        pause = next((f for f in findings if f.severity == "critical" and f.rule_id in C.PAUSE_ON_CRITICAL), None)
        if pause is not None:
            ttl = settings.gatekeeper_containment_pause_seconds
            redis.set(C.REDIS_TRIAL_PAUSE_KEY, json.dumps({"rule": pause.rule_id, "at": int(time.time())}), ex=ttl)
            if _first(redis, C.ACTION_PAUSE):
                actions.append(Action(C.ACTION_PAUSE, "anonymous_trial", pause.rule_id, C.UNDO_RESUME))
        for f in findings:
            if f.rule_id not in C.BLOCK_DOMAIN_RULES or f.severity == "info":
                continue
            for d in _domains(f):
                if redis.sadd(C.REDIS_BLOCKED_DOMAINS_KEY, d):
                    actions.append(Action(C.ACTION_BLOCK, d, f.rule_id, C.UNDO_UNBLOCK.format(domain=d)))
    except Exception as exc:  # noqa: BLE001 - containment must never stop detection or alerting
        log.warning(C.CONTAIN_FAILED_EVENT, error_type=type(exc).__name__)
    for a in actions:
        log.warning(C.CONTAIN_EVENT, action=a.kind, target=a.target, reason=a.reason)
    return actions


# ── Readers used by the trial routes (API process) ─────────────────────────

_cache: dict[str, Any] = {"at": 0.0, "paused": False, "domains": frozenset()}


def _redis() -> Any:
    import redis as _r
    return _r.Redis.from_url(settings.redis_url, socket_timeout=1, socket_connect_timeout=1)


def _state() -> dict[str, Any]:
    now = time.monotonic()
    if now - _cache["at"] < C.STATE_CACHE_SECONDS:
        return _cache
    try:
        r = _redis()
        _cache["paused"] = bool(r.exists(C.REDIS_TRIAL_PAUSE_KEY))
        _cache["domains"] = frozenset(_s(d) for d in r.smembers(C.REDIS_BLOCKED_DOMAINS_KEY))
    except Exception as exc:  # noqa: BLE001 - keep the last known state when Redis blips
        log.warning(C.CONTAIN_FAILED_EVENT, stage="read", error_type=type(exc).__name__)
    _cache["at"] = now
    return _cache


def trials_paused() -> bool:
    return bool(_state()["paused"])


def blocked_domains() -> frozenset[str]:
    return _state()["domains"]


def reset_cache() -> None:
    _cache.update(at=0.0, paused=False, domains=frozenset())


# ── Operator commands ──────────────────────────────────────────────────────

def main(argv: list[str], redis: Any = None) -> int:
    r = redis or _redis()
    cmd = argv[0] if argv else "status"
    if cmd == "resume":
        r.delete(C.REDIS_TRIAL_PAUSE_KEY, f"{C.REDIS_ACTION_PREFIX}:{C.ACTION_PAUSE}")
        print("trials resumed (GUARD_TRIAL_ENABLED still applies)")
    elif cmd == "unblock" and len(argv) == 2:
        print(f"unblocked {argv[1]}: {bool(r.srem(C.REDIS_BLOCKED_DOMAINS_KEY, argv[1].strip().lower()))}")
    elif cmd == "status":
        print(f"trials_paused={bool(r.exists(C.REDIS_TRIAL_PAUSE_KEY))} ttl={r.ttl(C.REDIS_TRIAL_PAUSE_KEY)}")
        print("blocked_domains=" + ",".join(sorted(_s(d) for d in r.smembers(C.REDIS_BLOCKED_DOMAINS_KEY))))
    else:
        print("usage: containment [status|resume|unblock <domain>]")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
