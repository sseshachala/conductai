"""Installation inventory. Scans report configuration, never enforcement authority."""
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert

from app.core.auth import get_guard_hook_auth, get_workspace_id, require_permission
from app.core.database import get_db
from app.modules.guard.models import DiscoveredAgent, DiscoveryScan
from app.modules.guard.discovery_constants import DEVICE_DELETE_PERMISSION, MAX_DRIFT_COUNT
from app.modules.guard.discovery_inventory import (
    FRAMEWORKS, agent_view, clean_evidence, delete_device, prune_expired, summarize, workspace_inventory,
    workspace_inventory_page,
)
from app.modules.guard.installation_protection import verified_count, with_protection
from app.modules.guard.routers.mcp_reconciliation import router as mcp_reconciliation_router

router = APIRouter(prefix="/guard/discover", tags=["guard"])
router.include_router(mcp_reconciliation_router)


class AgentIn(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    framework: str | None = Field(default=None, max_length=50)
    source: str | None = Field(default=None, max_length=20)
    installation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    detection: Literal["installed", "running", "possible_integration"] | None = None
    evidence: dict | None = None


class DriftIn(BaseModel):
    added: int = Field(ge=0, le=MAX_DRIFT_COUNT)
    removed: int = Field(ge=0, le=MAX_DRIFT_COUNT)
    changed: int = Field(ge=0, le=MAX_DRIFT_COUNT)


class ScanIn(BaseModel):
    schema_version: Literal[1, 2] = 1
    device_id: uuid.UUID | None = None
    triggered_by: Literal["cli", "watch"] = "cli"
    status: Literal["complete", "partial", "failed"] = "complete"
    errors: list[str] = Field(default_factory=list, max_length=20)
    config_only: bool = False
    agents: list[AgentIn] = Field(max_length=1000)
    # Opt-in sync (#2697): client retry key and drift against its last successful sync.
    sync_id: uuid.UUID | None = None
    drift: DriftIn | None = None

    @model_validator(mode="after")
    def validate_identity(self):
        if self.schema_version == 2:
            if self.device_id is None:
                raise ValueError("Device identity required")
            if any(not a.installation_id or not a.detection or a.framework not in FRAMEWORKS for a in self.agents):
                raise ValueError("Each finding requires a supported framework, installation identity and detection type")
            identities = [a.installation_id for a in self.agents]
            if len(set(identities)) != len(identities):
                raise ValueError("Duplicate installation identity")
        return self


@router.post("/scan", status_code=201)
def ingest_scan(body: ScanIn, workspace_id: str = Depends(get_guard_hook_auth), db: Session = Depends(get_db)):
    ws = uuid.UUID(workspace_id)
    now = datetime.now(timezone.utc)
    if body.sync_id is not None:
        replay = _replayed_scan(db, ws, body.sync_id, now)
        if replay is not None:
            return replay
    valid_errors = {"config_unreadable", "manifest_unreadable", "process_unreadable", "process_scan_unavailable", "scan_failed"}
    scan = DiscoveryScan(
        workspace_id=ws, triggered_by=body.triggered_by, status=body.status,
        agents_found=len(body.agents) if body.status != "failed" else 0, guard_coverage=None,
        started_at=now, completed_at=now,
        scan_config={"schema_version": body.schema_version, "device_id": str(body.device_id) if body.device_id else None,
                     "config_only": body.config_only, "errors": sorted(set(body.errors) & valid_errors),
                     **({"sync_id": str(body.sync_id)} if body.sync_id else {}),
                     **({"drift": body.drift.model_dump()} if body.drift else {})},
    )
    db.add(scan)
    db.flush()
    ids = []
    previous = {}
    if body.schema_version == 2 and body.status != "failed":
        previous = {r.installation_id: r.evidence or {} for r in db.query(DiscoveredAgent).filter(
            DiscoveredAgent.workspace_id == ws, DiscoveredAgent.device_id == body.device_id,
            DiscoveredAgent.installation_id.in_([a.installation_id for a in body.agents])).all()}
    if body.status != "failed":
        for agent in body.agents:
            normalized = body.schema_version == 2
            evidence = clean_evidence(agent.evidence) if normalized else None
            if evidence and evidence.get("gateway_configured"):
                if "gateway_connection_status" in evidence:
                    evidence["gateway_checked_at"] = now.isoformat()
                else:
                    old = previous.get(agent.installation_id, {})
                    for key in ("gateway_connection_status", "gateway_checked_at"):
                        if key in old:
                            evidence[key] = old[key]
            values = dict(
                scan_id=scan.id, name=agent.framework, framework=agent.framework,
                source=None if normalized else (agent.source or "legacy"),
                location=None, risk_score=None, under_guard=False, proxy_routed=False,
                evidence=evidence, last_seen_at=now,
            )
            statement = insert(DiscoveredAgent).values(
                id=uuid.uuid4(), workspace_id=ws, first_seen_at=now,
                device_id=body.device_id if normalized else None,
                installation_id=agent.installation_id if normalized else None,
                detection=agent.detection if normalized else None, **values,
            )
            if normalized:
                statement = statement.on_conflict_do_update(
                    constraint="uq_discovered_agents_installation", set_={**values, "detection": agent.detection})
            else:
                statement = statement.on_conflict_do_update(
                    constraint="uq_discovered_agents_workspace_framework_source", set_=values)
            ids.append(db.execute(statement.returning(DiscoveredAgent.id)).scalar_one())
    prune_expired(db, ws, now)
    db.commit()
    rows = db.query(DiscoveredAgent).filter(DiscoveredAgent.workspace_id == ws, DiscoveredAgent.id.in_(ids)).all() if ids else []
    agents = [agent_view(row, now) for row in rows]
    return {"scan_id": str(scan.id), "agents_found": len(agents), "status": body.status,
            "summary": summarize(agents), "agents": agents}


def _replayed_scan(db, ws, sync_id, now):
    """A retried sync whose first attempt was stored returns that result instead of a second scan."""
    scan = db.query(DiscoveryScan).filter(
        DiscoveryScan.workspace_id == ws, DiscoveryScan.scan_config["sync_id"].astext == str(sync_id)).first()
    if scan is None:
        return None
    rows = db.query(DiscoveredAgent).filter(DiscoveredAgent.workspace_id == ws, DiscoveredAgent.scan_id == scan.id).all()
    agents = [agent_view(row, now) for row in rows]
    return {"scan_id": str(scan.id), "agents_found": len(agents), "status": scan.status,
            "summary": summarize(agents), "agents": agents, "replayed": True}


@router.delete("/devices/{device_id}")
def forget_device(device_id: uuid.UUID, workspace_id: str = Depends(get_workspace_id),
                  _: str = Depends(require_permission(DEVICE_DELETE_PERMISSION)), db: Session = Depends(get_db)):
    """Sync consent withdrawal: delete one device's inventory in this workspace. Idempotent."""
    findings, scans = delete_device(db, workspace_id, device_id, datetime.now(timezone.utc))
    db.commit()
    return {"device_id": str(device_id), "deleted_findings": findings, "deleted_scans": scans}


@router.get("/scans")
def list_scans(workspace_id: str = Depends(get_workspace_id), db: Session = Depends(get_db), limit: int = Query(20, ge=1, le=100)):
    rows = db.query(DiscoveryScan).filter(DiscoveryScan.workspace_id == uuid.UUID(workspace_id)).order_by(
        DiscoveryScan.started_at.desc()).limit(limit).all()
    return [{"id": str(r.id), "triggered_by": r.triggered_by, "status": r.status,
             "agents_found": r.agents_found, "started_at": r.started_at, "completed_at": r.completed_at,
             "device_id": (r.scan_config or {}).get("device_id"),
             "drift": (r.scan_config or {}).get("drift"),
             "errors": (r.scan_config or {}).get("errors", [])} for r in rows]


@router.get("/agents")
def list_agents(workspace_id: str = Depends(get_workspace_id), db: Session = Depends(get_db),
                under_guard: bool | None = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                inventory: Literal["all", "current", "legacy"] = "all"):
    agents = workspace_inventory_page(db, workspace_id, inventory=inventory, under_guard=under_guard,
                                      limit=limit, offset=offset)
    # Configured, observed and verified are reported separately (#2696).
    return with_protection(db, workspace_id, agents)


@router.post("/agents/{agent_id}/register")
def register_agent(agent_id: uuid.UUID, workspace_id: str = Depends(get_workspace_id), db: Session = Depends(get_db)):
    row = db.query(DiscoveredAgent).filter(DiscoveredAgent.id == agent_id, DiscoveredAgent.workspace_id == uuid.UUID(workspace_id)).first()
    if row is None:
        raise HTTPException(404, "Agent not found")
    raise HTTPException(409, detail={"message": "Registration cannot prove protection. Configure the integration and rescan.",
                                     "remediation": agent_view(row)["remediation"]})


@router.get("/summary")
def discovery_summary(workspace_id: str = Depends(get_workspace_id), db: Session = Depends(get_db)):
    agents = with_protection(db, workspace_id, workspace_inventory(db, workspace_id))
    result = summarize(agents)
    result["verified_installations"] = verified_count(agents)
    latest = db.query(DiscoveryScan).filter(DiscoveryScan.workspace_id == uuid.UUID(workspace_id), DiscoveryScan.status == "complete").order_by(
        DiscoveryScan.completed_at.desc()).first()
    result["last_successful_scan_at"] = latest.completed_at if latest else None
    return result
