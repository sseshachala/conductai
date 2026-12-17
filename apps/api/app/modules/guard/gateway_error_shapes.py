"""Provider-native error bodies for gateway refusals (#2689).

Clients on the Anthropic- and OpenAI-compatible routes parse provider error
envelopes to decide whether to back off, so a refusal that Conduct generates
must look like the provider's own. Conduct's rule reference travels in the
message text and the ``X-Conduct-Rule`` header, never in the envelope shape.
"""
from __future__ import annotations

from fastapi.responses import JSONResponse

from app.modules.guard import gateway_error_constants as EC

__all__ = ["client_operation", "provider_error_response", "wire_family"]


def wire_family(operation: str | None) -> str | None:
    """Return the client-facing wire family, or None for an unknown operation."""
    if operation in EC.ANTHROPIC_OPERATIONS:
        return EC.FAMILY_ANTHROPIC
    if operation in EC.OPENAI_OPERATIONS:
        return EC.FAMILY_OPENAI
    return None


def client_operation(st) -> str:
    """Wire protocol the client speaks (mirrors ``gateway_phase_dispatch.stream_operation``)."""
    plan = st.v2_plan
    if plan is not None:
        return "openai_chat_completions" if getattr(plan, "needs_anthropic_conversion", False) else plan.operation
    if st.request.url.path.endswith("/responses"):
        return EC.OPERATION_OPENAI_RESPONSES
    return EC.OPERATION_ANTHROPIC if st.provider == "anthropic" else EC.OPERATION_OPENAI_CHAT


def provider_error_response(
    operation: str | None,
    status: int,
    kind: str,
    message: str,
    *,
    rule_id: str | None = None,
    retry_after: int | None = None,
    openai_type: str | None = None,
) -> JSONResponse | None:
    """Build a refusal in the caller's provider shape, or None to use the default.

    ``kind`` is one of ``EC.KIND_*``. ``openai_type`` refines OpenAI's ``type``
    (for example ``requests`` or ``tokens`` on a rate limit).
    """
    family = wire_family(operation)
    if family is None:
        return None
    text = f"{message} (Conduct rule: {rule_id})" if rule_id else message
    if family == EC.FAMILY_ANTHROPIC:
        body = {"type": "error", "error": {"type": EC.ANTHROPIC_TYPES[kind], "message": text}}
    else:
        err_type, code = EC.OPENAI_TYPES[kind]
        body = {"error": {"message": text, "type": openai_type or err_type, "param": None, "code": code}}
    headers: dict[str, str] = {}
    if retry_after is not None:
        headers["Retry-After"] = str(int(retry_after))
    if rule_id:
        headers[EC.HEADER_RULE] = rule_id
    return JSONResponse(status_code=status, content=body, headers=headers)
