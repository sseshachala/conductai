"""Read-only entitlement view for the caller's workspace (E01-S03, #2680)."""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.entitlements import constants as c
from app.modules.entitlements.matrix import spec_for
from app.modules.entitlements.service import workspace_plan

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/entitlements", tags=["entitlements"])


class EntitlementsOut(BaseModel):
    matrix_version: str
    workspace_id: str
    plan: str
    features: dict[str, str]  # feature id -> capability class
    limits: dict[str, float | int | None]
    protected_features: list[str]


@router.get("/current", response_model=EntitlementsOut)
def get_current_entitlements(
    workspace_id: str = Depends(get_workspace_id),
    _perm: str = Depends(require_permission("platform.workflows.view")),
    db: Session = Depends(get_db),
) -> EntitlementsOut:
    plan = workspace_plan(db, workspace_id)
    spec = spec_for(plan)
    log.info("entitlements.read", workspace_id=workspace_id, plan=spec.plan)
    return EntitlementsOut(
        matrix_version=c.MATRIX_VERSION, workspace_id=workspace_id, plan=spec.plan,
        features=dict(spec.features), limits=dict(spec.limits),
        protected_features=sorted(c.PROTECTED_FEATURES),
    )
