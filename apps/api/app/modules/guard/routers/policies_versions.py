"""ConductGuard — reviewed policy versions (#2687 slice 3).

GET  /guard/policies/publish-state              — effective vs saved state, stale clients
GET  /guard/policies/draft-diff                 — diff of the saved draft against the published version
GET  /guard/policies/versions                   — version history (newest first)
GET  /guard/policies/versions/{version}         — one version with its effective rules
POST /guard/policies/publish                    — publish the reviewed draft as version N+1
POST /guard/policies/versions/{version}/rollback — publish a copy of an older version as N+1
POST /guard/policies/draft/discard              — reset the saved draft to the published version

Reads need ``guard.policies.view``. Publish and rollback need
``guard.policies.publish`` *and* a signed-in person: agent and machine tokens
are refused so an agent can never publish its own policy change.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.auth import _bearer, get_clerk_user_email, get_user_id, get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard import policy_publish_constants as C
from app.modules.guard import policy_sync_state as sync_state
from app.modules.guard import policy_versions as versions
from app.modules.guard.models import get_policy_hash
from app.modules.guard.routers.policies_helpers import _ws_uuid
from app.modules.guard import policy_draft_discard as discard
from app.modules.guard.routers.policies_versions_schemas import (
    DiscardDraftIn,
    DiscardDraftOut,
    DraftDiffOut,
    PublishIn,
    PublishOut,
    PublishStateOut,
    RollbackIn,
    VersionDetailOut,
    VersionOut,
)

router = APIRouter(prefix="/guard/policies", tags=["guard-policies"])

HUMAN_REQUIRED = (
    "Publishing a policy version requires a signed-in person. "
    "Agent and machine tokens cannot publish or roll back policy."
)


def require_human_publisher(
    user_id: Annotated[str | None, Depends(get_user_id)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> str:
    """Refuse machine credentials and identities without a user session."""
    token = credentials.credentials if credentials else ""
    if not user_id or token.startswith(C.MACHINE_TOKEN_PREFIXES):
        raise HTTPException(status_code=403, detail=HUMAN_REQUIRED)
    return user_id


def _actor(user_id: str) -> versions.Actor:
    return versions.Actor(user_id=user_id, email=get_clerk_user_email(user_id))


def _conflict(exc: versions.PublishConflict) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": exc.code, "message": exc.message, "current_version": exc.current_version,
    })


@router.get("/publish-state", response_model=PublishStateOut)
def get_publish_state(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.policies.view")),
):
    """Which version is in effect, whether the saved policy has unpublished
    changes, and which hook clients were last served an older policy."""
    return sync_state.publish_state(db, _ws_uuid(workspace_id))


@router.get("/draft-diff", response_model=DraftDiffOut)
def get_draft_diff(
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.policies.view")),
):
    """Diff the saved draft against the published version. Send the returned
    ``base_version`` and ``draft_hash`` back to ``POST /publish``."""
    ws = _ws_uuid(workspace_id)
    latest = versions.latest_version(db, ws)
    inputs = versions.draft_inputs(db, ws)
    digest = versions.content_hash(inputs)
    diff = versions.diff_inputs(latest.snapshot if latest else None, inputs, include_values=True)
    return DraftDiffOut(
        mode=C.MODE_REVIEWED if latest else C.MODE_DIRECT,
        base_version=latest.version if latest else 0,
        draft_hash=digest,
        has_changes=bool(latest and latest.content_hash != digest),
        diff=diff,
    )


@router.get("/versions", response_model=list[VersionOut])
def list_policy_versions(
    limit: int = Query(50, ge=1, le=C.VERSIONS_PAGE_MAX),
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.policies.view")),
):
    return [sync_state.version_out(r) for r in versions.list_versions(db, _ws_uuid(workspace_id), limit)]


@router.get("/versions/{version}", response_model=VersionDetailOut)
def get_policy_version(
    version: int,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    _: str = Depends(require_permission("guard.policies.view")),
):
    from datetime import datetime, timezone

    from app.modules.guard.policy_engine import build_from_inputs

    try:
        row = versions.get_version(db, _ws_uuid(workspace_id), version)
    except versions.VersionNotFound:
        raise HTTPException(status_code=404, detail="Policy version not found")
    now = datetime.now(timezone.utc)
    rules = {p: build_from_inputs(row.snapshot, p, now) for p in C.DIFF_PERSONAS}
    return VersionDetailOut(**sync_state.version_out(row), rules=rules)


@router.post("/publish", response_model=PublishOut, status_code=201)
def publish_policy(
    body: PublishIn,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str = Depends(require_human_publisher),
    _: str = Depends(require_permission("guard.policies.publish")),
):
    """Publish the reviewed draft. 409 when the published version or the draft
    changed since the caller reviewed the diff, or when nothing changed."""
    ws = _ws_uuid(workspace_id)
    try:
        row = versions.publish(db, ws, actor=_actor(user_id), base_version=body.base_version,
                               draft_hash=body.draft_hash, note=body.note)
    except versions.PublishConflict as exc:
        raise _conflict(exc)
    return PublishOut(version=sync_state.version_out(row),
                      effective_policy_hash=get_policy_hash(db, ws, "agent") or "")


@router.post("/versions/{version}/rollback", response_model=PublishOut, status_code=201)
def rollback_policy(
    version: int,
    body: RollbackIn,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str = Depends(require_human_publisher),
    _: str = Depends(require_permission("guard.policies.publish")),
):
    """Publish a copy of ``version`` as the next version. Unpublished draft
    edits are kept and will show as a diff against the rolled-back policy."""
    ws = _ws_uuid(workspace_id)
    try:
        row = versions.rollback(db, ws, version, actor=_actor(user_id),
                                base_version=body.base_version, note=body.note)
    except versions.VersionNotFound:
        raise HTTPException(status_code=404, detail="Policy version not found")
    except versions.PublishConflict as exc:
        raise _conflict(exc)
    return PublishOut(version=sync_state.version_out(row),
                      effective_policy_hash=get_policy_hash(db, ws, "agent") or "")


@router.post("/draft/discard", response_model=DiscardDraftOut)
def discard_policy_draft(
    body: DiscardDraftIn,
    db: Session = Depends(get_db),
    workspace_id: str = Depends(get_workspace_id),
    user_id: str = Depends(require_human_publisher),
    _: str = Depends(require_permission("guard.policies.edit")),
):
    """Throw away unpublished edits: the saved policy goes back to the published
    version. Enforcement is unchanged. 409 when the draft or published version
    changed since the caller looked, or when there is nothing to discard."""
    ws = _ws_uuid(workspace_id)
    try:
        result = discard.discard_draft(db, ws, actor=_actor(user_id), base_version=body.base_version,
                                       draft_hash=body.draft_hash)
    except versions.PublishConflict as exc:
        raise _conflict(exc)
    return DiscardDraftOut(discarded=result.discarded, matches_published=result.matches_published,
                           remaining_changes=result.remaining_changes)
