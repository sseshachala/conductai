"""GET /api/v1/contracts: read-only contract catalogue (E01-S04, #2681)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.contracts.catalogue import build_catalogue
from app.core.auth import get_workspace_id, require_permission

router = APIRouter(prefix="/api/v1/contracts", tags=["contracts"])


@router.get("")
def get_contracts(
    _workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.policies.view")),
) -> dict[str, Any]:
    """JSON Schemas for shared entities and the security-event envelope.

    Static metadata, no tenant data; still authenticated and permission-gated.
    """
    return build_catalogue()
