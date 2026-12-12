"""Lens LLM error taxonomy and client-safe message mapping.

Nothing in this module returns raw exception text for provider/upstream
failures: those can embed Cloudflare ray ids, request ids, endpoint details
and provider response bodies. Only the dedicated user-safe exception types
(`LensConfigError`, `LensGuardBlocked`) pass their own message through.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

import structlog

from app.modules.glens import llm_constants as C

log = structlog.get_logger(__name__)


class LensConfigError(ValueError):
    """Missing/unreadable workspace credential. Message is written for end users."""


class LensGuardBlocked(Exception):
    """Guard policy blocked a Lens LLM call. Message is a policy statement for users."""


@dataclass(frozen=True)
class ClassifiedError:
    category: str
    status: int | None
    provider: str | None
    user_message: str
    reference: str | None = None


def _status_of(exc: BaseException) -> int | None:
    for attr in ("status", "status_code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    return None


def _category_for_status(status: int | None, *, upstream: bool) -> str:
    if status in C.STATUS_RATE_LIMIT or status == 402:
        return C.CAT_RATE_LIMIT
    # LLMUpstreamError 401/403 are edge/WAF interceptions, not key rejections.
    if status in C.STATUS_AUTH and not upstream:
        return C.CAT_AUTH
    if status is not None and (status == 0 or status == 408 or status >= 500):
        return C.CAT_UNAVAILABLE
    if upstream:
        return C.CAT_UNAVAILABLE
    return C.CAT_UNKNOWN


def classify_exception(exc: BaseException) -> ClassifiedError:
    """Map any exception to a category + client-safe message (no side effects)."""
    from app.guard.gateway_errors import GuardedLLMBlocked
    from app.runtime.llm_client import GuardProxyBlocked, LLMUpstreamError

    if isinstance(exc, LensGuardBlocked):
        return ClassifiedError(C.CAT_GUARD, None, None, str(exc)[:240])
    if isinstance(exc, GuardedLLMBlocked):
        detail = (exc.detail or "")[:200]
        return ClassifiedError(C.CAT_GUARD, exc.status, None, f"Guard blocked Lens call: {detail}")
    if isinstance(exc, GuardProxyBlocked) and exc.error_type == "guard_block":
        return ClassifiedError(C.CAT_GUARD, exc.status, exc.provider, f"Guard blocked Lens call: {exc.message[:200]}")
    if isinstance(exc, LensConfigError):
        return ClassifiedError(C.CAT_CONFIG, None, None, str(exc))

    upstream = isinstance(exc, LLMUpstreamError)
    provider = getattr(exc, "provider", None)
    status = _status_of(exc)
    if status is None:
        try:
            import httpx
            if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                status = 0
        except Exception:  # pragma: no cover - httpx always present
            pass
        if isinstance(exc, (TimeoutError, ConnectionError)):
            status = 0
    if status is None:
        return ClassifiedError(C.CAT_UNKNOWN, None, provider, "")

    cat = _category_for_status(status, upstream=upstream)
    msg = {
        C.CAT_RATE_LIMIT: C.MSG_RATE_LIMIT,
        C.CAT_AUTH: C.MSG_AUTH,
        C.CAT_UNAVAILABLE: C.MSG_UNAVAILABLE,
    }.get(cat, "")
    return ClassifiedError(cat, status, provider if isinstance(provider, str) else None, msg)


def client_safe_error(exc: BaseException, *, logger=None, **log_ctx) -> ClassifiedError:
    """Classify and log; unknown errors get a short reference id tied to the
    server-side log entry. The returned `user_message` is safe to send to the browser."""
    info = classify_exception(exc)
    ref = None
    if info.category == C.CAT_UNKNOWN or not info.user_message:
        ref = uuid.uuid4().hex[:8]
        info = ClassifiedError(C.CAT_UNKNOWN, info.status, info.provider, C.MSG_UNKNOWN.format(ref=ref), ref)
    (logger or log).error(
        "glens.stream.failed",
        category=info.category,
        status=info.status,
        provider=info.provider,
        error_type=type(exc).__name__,
        reference=ref,
        exc_info=info.category == C.CAT_UNKNOWN,
        **log_ctx,
    )
    return info
