"""Map unstorable request input (NUL bytes) to 422 instead of an unhandled 500.

PostgreSQL text cannot hold U+0000; psycopg2 raises ``ValueError('A string
literal cannot contain NUL (0x00) characters.')`` when one reaches a query.
Fuzzers send ``\\u0000`` in JSON to find exactly this, so it is a client error.

Registered for ``ValueError`` so it runs in Starlette's ExceptionMiddleware,
inside the user middleware: the probe-burst limiter then sees (and counts) the
422. Any other ValueError is re-raised to the generic 500 handler.
"""
from __future__ import annotations

import structlog
from fastapi import Request
from fastapi.responses import JSONResponse

log = structlog.get_logger(__name__)

NUL_ERROR_MARKER = "cannot contain NUL (0x00)"
NUL_DETAIL = "invalid_input: NUL characters are not allowed"
LOG_EVENT_NUL_REJECTED = "http.input_rejected_nul"


def is_nul_input_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ValueError) and NUL_ERROR_MARKER in str(cur):
            return True
        cur = getattr(cur, "orig", None) or cur.__cause__ or cur.__context__
    return False


async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
    if not is_nul_input_error(exc):
        raise exc
    log.warning(LOG_EVENT_NUL_REJECTED, method=request.method, path=request.url.path)
    return JSONResponse(status_code=422, content={"detail": NUL_DETAIL})
