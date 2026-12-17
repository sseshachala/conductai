"""One evidence projection for the API, Lens, MCP and knowledge index."""
from datetime import datetime, timedelta, timezone
import uuid
import re

import structlog
from sqlalchemy import and_, exists, func, not_, or_
from sqlalchemy.dialects.postgresql import insert

from app.modules.guard.discovery_constants import INVENTORY_RETENTION, STATUS_DELETED, TRIGGER_FORGET
from app.modules.guard.models import DiscoveredAgent, DiscoveryScan
from app.core.tool_catalog import CATALOG, TOOLS as TOOL_CATALOG

log = structlog.get_logger(__name__)
FRESH_FOR = timedelta(hours=24)
SIGNALS = {"tool_installation", "running_executable", "dependency_manifest"}
TOOLS = set(TOOL_CATALOG)
FRAMEWORKS = TOOLS | {"langchain", "crewai", "autogen", "openai-agents", "llama-index"}
GATEWAY_CHECKS = set(CATALOG["gateway_check_statuses"])


def clean_mcp_servers(value):
    if not isinstance(value, list):
        return []
    records = {}
    for item in value[:100]:
        if not isinstance(item, dict):
            continue
        identity = item.get("id")
        if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
            continue
        name = item.get("name")
        name = name if isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name) else "redacted"
        if re.match(r"(?i)(cond_|sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)", name):
            name = "redacted"
        scope = item.get("scope")
        transport = item.get("transport")
        if scope not in ("user", "legacy-user", "project") or transport not in ("stdio", "http", "sse", "streamable-http", "unknown"):
            continue
        records[identity] = {"id": identity, "name": name, "scope": scope,
                             "transport": transport, "disabled": item.get("disabled") is True}
    return list(records.values())


def clean_evidence(value):
    value = value if isinstance(value, dict) else {}
    signals = value.get("signals", [])
    return {
        **({"mcp_servers": clean_mcp_servers(value["mcp_servers"])} if "mcp_servers" in value else {}),
        **({"gateway_connection_status": value["gateway_connection_status"]}
           if isinstance(value.get("gateway_connection_status"), str) and value["gateway_connection_status"] in GATEWAY_CHECKS else {}),
        "signals": sorted({s for s in signals if isinstance(s, str) and s in SIGNALS}) if isinstance(signals, list) else [],
        **{key: value[key] for key in ("hooks_configured", "mcp_configured", "gateway_configured", "config_unreadable")
           if isinstance(value.get(key), bool)},
    }


def guided_steps(framework):
    """Finding -> reviewed policy and setup -> harmless verification (#2696)."""
    return [
        {"command": f"conduct guard tool setup --tool {framework} --dry-run", "description": "Review the planned configuration edits; nothing is written."},
        {"command": f"conduct guard tool setup --tool {framework}", "description": "Apply. Only Conduct-owned entries change; previous files are backed up."},
        {"command": "conduct guard sync", "description": "Pull the workspace's published (reviewed) policy, then restart the tool."},
        {"command": f"conduct guard tool verify --tool {framework}", "description": "Harmless allow and canary block through the installed hook; recorded as synthetic verification."},
        {"command": f"conduct guard tool remove --tool {framework} --dry-run", "description": "To undo: review a removal that keeps configuration Conduct does not own."},
    ]


def _recent(value, now):
    if value is None:
        return False
    value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return now - FRESH_FOR <= value <= now


def agent_view(row, now=None):
    now = now or datetime.now(timezone.utc)
    evidence = clean_evidence(row.evidence)
    normalized = bool(row.device_id and row.installation_id)
    fresh = normalized and _recent(row.last_seen_at, now)
    observed = normalized and bool(row.hook_event_id) and _recent(row.hook_observed_at, now)
    hooks = "observed" if observed else "configured" if fresh and evidence.get("hooks_configured") else "unverified"
    gateway = "configured" if fresh and evidence.get("gateway_configured") else "unverified"
    checked_at = None
    try:
        checked_at = datetime.fromisoformat((row.evidence or {}).get("gateway_checked_at", ""))
    except (ValueError, TypeError):
        pass
    if gateway == "configured" and _recent(checked_at, now):
        gateway = evidence.get("gateway_connection_status", gateway)
    detection = row.detection if normalized and row.detection in {"installed", "running", "possible_integration"} else "legacy_unverified"
    if detection == "possible_integration":
        action = {"label": "Review integration", "command": None,
                  "detail": "A dependency declaration does not prove an agent is running. Review its runtime and configure a Gateway integration with a Conduct credential."}
    elif hooks == "observed":
        action = {"label": "Hook activity confirmed", "command": None,
                  "detail": "No hook setup action is needed. Recent installation-linked hook activity is recorded."}
    elif row.framework in TOOLS:
        action = {"label": "Review and configure", "command": f"conduct guard tool setup --tool {row.framework} --dry-run",
                  "detail": "Run on this device to review the planned edits. Conduct changes only its own entries and keeps backups. Configuration alone does not prove all calls are governed.",
                  "steps": guided_steps(row.framework)}
    else:
        action = {"label": "Rescan device", "command": "conduct guard discover",
                  "detail": "Upgrade the CLI and rescan. Legacy records cannot identify an individual installation."}
    return {
        "id": str(row.id), "name": row.framework or "Unknown", "framework": row.framework,
        "source": "inventory" if normalized else row.source, "location": None, "risk_score": None,
        "device_id": str(row.device_id) if row.device_id else None,
        "installation_id": row.installation_id, "detection": detection,
        "freshness": "fresh" if fresh else "stale" if normalized else "unverified",
        "hooks_status": hooks, "gateway_status": gateway,
        "gateway_checked_at": checked_at if normalized else None,
        "gateway_remediation": {"label": "Gateway connection check", "command": "conduct guard discover --verify-gateway",
                                "detail": "A CLI-reported authenticated model-list check verifies connectivity with the CLI credential, not this tool's inference traffic or provider credentials."},
        "mcp_configured": fresh and evidence.get("mcp_configured", False),
        "under_guard": observed, "proxy_routed": False,
        "first_seen_at": row.first_seen_at, "last_seen_at": row.last_seen_at,
        "hook_observed_at": row.hook_observed_at,
        "hook_event_id": str(row.hook_event_id) if row.hook_event_id else None,
        "evidence": evidence if normalized else {}, "remediation": action,
        "evidence_note": "Hook activity is a reported, installation-linked event, not proof of continuous enforcement. Gateway configuration is not proof of model traffic.",
    }


def summarize(agents):
    return {
        "total": len(agents),
        "confirmed": sum(a["detection"] in {"installed", "running"} for a in agents),
        "possible_integrations": sum(a["detection"] == "possible_integration" for a in agents),
        "recent_hook_evidence": sum(a["hooks_status"] == "observed" for a in agents),
        "needs_attention": sum(a["detection"] != "legacy_unverified" and (a["hooks_status"] != "observed" or a["freshness"] != "fresh") for a in agents),
        "stale": sum(a["freshness"] == "stale" for a in agents),
        "legacy_unverified": sum(a["detection"] == "legacy_unverified" for a in agents),
        "evidence_note": "Counts represent findings, not a universal protection percentage. Missing or stale evidence is not proof of no activity.",
    }


def workspace_inventory(db, workspace_id):
    rows = db.query(DiscoveredAgent).filter(DiscoveredAgent.workspace_id == uuid.UUID(str(workspace_id))).order_by(
        DiscoveredAgent.last_seen_at.desc(), DiscoveredAgent.id).all()
    now = datetime.now(timezone.utc)
    return [agent_view(row, now) for row in rows]


def workspace_inventory_page(db, workspace_id, *, inventory="all", under_guard=None, limit=100, offset=0):
    """Same rows/order as workspace_inventory() + Python filters, filtered and sliced in SQL."""
    now = datetime.now(timezone.utc)
    D = DiscoveredAgent
    normalized = and_(D.device_id.isnot(None), D.installation_id.isnot(None), D.installation_id != "")
    q = db.query(D).filter(D.workspace_id == uuid.UUID(str(workspace_id)))
    if inventory != "all":
        current = and_(normalized, func.coalesce(D.detection, "").in_(("installed", "running", "possible_integration")))
        q = q.filter(not_(current) if inventory == "legacy" else current)
    if under_guard is not None:
        observed = and_(normalized, D.hook_event_id.isnot(None), D.hook_observed_at.isnot(None),
                        D.hook_observed_at >= now - FRESH_FOR, D.hook_observed_at <= now)
        q = q.filter(observed if under_guard else not_(observed))
    rows = q.order_by(D.last_seen_at.desc(), D.id).offset(offset).limit(limit).all()
    return [agent_view(row, now) for row in rows]


def observe_hook(db, workspace_id, device_id, installation_id, framework, event_id, now):
    """Only the event ingestion path can set an observation; scans cannot forge it."""
    if not device_id or not installation_id or framework not in TOOLS:
        return
    statement = insert(DiscoveredAgent).values(
        id=uuid.uuid4(), workspace_id=workspace_id, device_id=device_id,
        installation_id=installation_id, framework=framework, name=framework,
        source=None, detection="running", evidence={}, under_guard=False, proxy_routed=False,
        first_seen_at=now, last_seen_at=now, hook_observed_at=now, hook_event_id=event_id,
    )
    db.execute(statement.on_conflict_do_update(
        constraint="uq_discovered_agents_installation",
        set_={"hook_observed_at": now, "hook_event_id": event_id},
    ))


def _unreferenced_scans():
    return ~exists().where(DiscoveredAgent.scan_id == DiscoveryScan.id)


def prune_expired(db, workspace_id, now):
    """Retention: device-linked rows with no scan or hook evidence inside the window, then orphan scans."""
    ws = uuid.UUID(str(workspace_id))
    cutoff = now - INVENTORY_RETENTION
    D = DiscoveredAgent
    agents = db.query(D).filter(
        D.workspace_id == ws, D.device_id.isnot(None), D.last_seen_at < cutoff,
        or_(D.hook_observed_at.is_(None), D.hook_observed_at < cutoff),
    ).delete(synchronize_session=False)
    scans = db.query(DiscoveryScan).filter(
        DiscoveryScan.workspace_id == ws, DiscoveryScan.started_at < cutoff, _unreferenced_scans(),
    ).delete(synchronize_session=False)
    if agents or scans:
        log.info("discovery.retention_pruned", workspace_id=str(ws), findings=agents, scans=scans)
    return agents, scans


def delete_device(db, workspace_id, device_id, now):
    """Consent withdrawal: remove one device's findings and scans; keep a content-free tombstone."""
    ws = uuid.UUID(str(workspace_id))
    findings = db.query(DiscoveredAgent).filter(
        DiscoveredAgent.workspace_id == ws, DiscoveredAgent.device_id == device_id,
    ).delete(synchronize_session=False)
    scans = db.query(DiscoveryScan).filter(
        DiscoveryScan.workspace_id == ws,
        DiscoveryScan.scan_config["device_id"].astext == str(device_id),
        DiscoveryScan.triggered_by != TRIGGER_FORGET,
        _unreferenced_scans(),
    ).delete(synchronize_session=False)
    db.add(DiscoveryScan(
        workspace_id=ws, triggered_by=TRIGGER_FORGET, status=STATUS_DELETED, agents_found=0,
        started_at=now, completed_at=now,
        scan_config={"device_id": str(device_id), "deleted_findings": findings, "deleted_scans": scans},
    ))
    log.info("discovery.device_deleted", workspace_id=str(ws), findings=findings, scans=scans)
    return findings, scans
