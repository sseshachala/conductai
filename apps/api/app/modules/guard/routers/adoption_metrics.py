"""GET /guard/metrics/adoption — per-workspace adoption and protected-agent measures (#2682).

Aggregate counts only; no identifiers or content. Org-wide aggregation is not
offered: no platform-admin role exists in the permission matrix.
"""
from __future__ import annotations

from datetime import datetime, timezone

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard import adoption_metrics_cache as cache
from app.modules.guard.adoption_metrics import compute_adoption_metrics
from app.modules.guard.adoption_metrics_constants import CACHE_LOG_EVENT, DEFAULT_WEEKS, MAX_WEEKS

log = structlog.get_logger("app.modules.guard.adoption_metrics")

router = APIRouter(prefix="/guard/metrics", tags=["guard"])


@router.get("/adoption")
def adoption_metrics(
    weeks: int = Query(default=DEFAULT_WEEKS, ge=1, le=MAX_WEEKS),
    workspace_id: str = Depends(get_workspace_id),
    _permission: str = Depends(require_permission("guard.activity.view_all")),
    db: Session = Depends(get_db),
):
    # Permission and workspace resolution already ran (dependencies); the cache key is per workspace.
    cached = cache.get(workspace_id, weeks)
    if cached is not None:
        log.info(CACHE_LOG_EVENT, outcome="hit", workspace_id=str(workspace_id), weeks=weeks)
        return {**cached, "cached": True}
    log.info(CACHE_LOG_EVENT, outcome="miss", workspace_id=str(workspace_id), weeks=weeks)
    try:
        result = compute_adoption_metrics(db, workspace_id, weeks=weeks)
        result["computed_at"] = datetime.now(timezone.utc).isoformat()
        cache.put(workspace_id, weeks, result)
        return {**result, "cached": False}
    except SQLAlchemyError as exc:
        log.error("guard.adoption_metrics.failed", workspace_id=str(workspace_id), error=type(exc).__name__)
        raise HTTPException(status_code=503, detail="Adoption metrics are temporarily unavailable")
