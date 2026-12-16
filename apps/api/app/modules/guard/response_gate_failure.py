"""What the gateway does when its response check cannot run (#2686).

The prompt check already follows the workspace's ``deny_on_error`` setting.
The response check used to let every response through on any error. Now it
follows the same setting: block when the workspace denies on error (the
default), otherwise let the response through and record the fail-open.
"""
from __future__ import annotations

import uuid

import structlog
from fastapi.responses import JSONResponse

from app.modules.guard import fail_mode_constants as FM

log = structlog.get_logger(__name__)


def workspace_denies_on_error(workspace_id: str) -> bool:
    """The workspace's deny_on_error setting; True when it cannot be read."""
    try:
        from app.core.database import SessionLocal
        from app.core.workspace_context import set_workspace_rls
        from app.modules.guard.models import GuardConfig
        from app.modules.guard.policy_engine import canonical_workspace_id

        ws = canonical_workspace_id(workspace_id)
        db = SessionLocal()
        try:
            set_workspace_rls(db, ws)
            cfg = db.query(GuardConfig).filter(GuardConfig.workspace_id == uuid.UUID(str(ws))).first()
            return bool(cfg.deny_on_error) if cfg else FM.DEFAULT_DENY_ON_ERROR
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - unknown setting means the safe default
        log.warning("guard.proxy.deny_on_error_lookup_failed", error_type=type(exc).__name__)
        return FM.DEFAULT_DENY_ON_ERROR


def response_gate_error(response: JSONResponse, *, workspace_id: str, error: BaseException) -> JSONResponse:
    """Block, or pass through and record, a response whose check failed."""
    deny = workspace_denies_on_error(workspace_id)
    log.warning(
        "guard.proxy.response_gate_error",
        workspace_id=workspace_id, error_type=type(error).__name__, denied=deny,
    )
    if deny:
        return JSONResponse(
            status_code=FM.RESPONSE_GATE_ERROR_STATUS,
            content={"error": {
                "type": FM.RESPONSE_GATE_ERROR_TYPE,
                "message": FM.RESPONSE_GATE_ERROR_MESSAGE,
                "gate": "response",
            }},
        )
    try:
        from app.modules.guard.observability import record_fail_open
        record_fail_open(None, workspace_id=workspace_id, surface=FM.FAIL_OPEN_SURFACE_RESPONSE, error=error)
    except Exception as obs_err:  # noqa: BLE001 - observability must not change the decision
        log.warning("guard.observability.record_fail_open_failed", error_type=type(obs_err).__name__)
    return response
