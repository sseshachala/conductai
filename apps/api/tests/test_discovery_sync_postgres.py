"""Opt-in scan sync (#2697): replay, drift, consent withdrawal, tenant isolation and retention."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.guard.discovery_constants import DEVICE_DELETE_PERMISSION, INVENTORY_RETENTION
from app.modules.guard.models import DiscoveredAgent, DiscoveryScan
from app.modules.guard.routers.discovery import ScanIn, forget_device, ingest_scan, list_scans, router
from tests.test_discovery_evidence_postgres import WS, database, scan  # noqa: F401 — shared fixture



def test_retried_sync_is_one_scan_and_drift_is_recorded(database):
    device, sync_id = uuid.uuid4(), uuid.uuid4()
    with Session(database) as db:
        first = ingest_scan(scan(device, sync_id=sync_id, drift={"added": 1, "removed": 0, "changed": 2}), str(WS), db)
        again = ingest_scan(scan(device, sync_id=sync_id), str(WS), db)
        assert again["replayed"] is True and again["scan_id"] == first["scan_id"]
        assert again["agents"][0]["id"] == first["agents"][0]["id"]
        assert db.query(DiscoveryScan).filter(DiscoveryScan.workspace_id == WS).count() == 1
        history = list_scans(str(WS), db, 20)
        assert history[0]["drift"] == {"added": 1, "removed": 0, "changed": 2}


def test_drift_counts_are_bounded():
    with pytest.raises(ValueError):
        ScanIn(schema_version=2, device_id=uuid.uuid4(), agents=[], drift={"added": -1, "removed": 0, "changed": 0})


def test_forget_deletes_only_this_device_in_this_workspace(database):
    mine, theirs, other_ws = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(database) as db:
        db.execute(text("INSERT INTO workspaces VALUES (:id)"), {"id": other_ws})
        db.commit()
        ingest_scan(scan(mine), str(WS), db)
        ingest_scan(scan(theirs), str(WS), db)
        ingest_scan(scan(mine), str(other_ws), db)
        result = forget_device(mine, str(WS), "developer", db)
        assert result == {"device_id": str(mine), "deleted_findings": 1, "deleted_scans": 1}
        remaining = {(r.workspace_id, r.device_id) for r in db.query(DiscoveredAgent).filter(DiscoveredAgent.device_id.isnot(None))}
        assert remaining == {(WS, theirs), (other_ws, mine)}
        tombstone = list_scans(str(WS), db, 20)[0]
        assert (tombstone["triggered_by"], tombstone["status"], tombstone["agents_found"]) == ("forget", "deleted", 0)
        # Idempotent: a second withdrawal deletes nothing and does not fail.
        assert forget_device(mine, str(WS), "developer", db)["deleted_findings"] == 0


def test_forget_endpoint_requires_seeded_permission():
    import inspect
    from pathlib import Path
    route = next(r for r in router.routes if getattr(r, "path", "") == "/guard/discover/devices/{device_id}")
    assert route.methods == {"DELETE"}
    assert "require_permission(DEVICE_DELETE_PERMISSION)" in inspect.getsource(forget_device)
    seeds = "".join(p.read_text() for p in (Path(__file__).resolve().parents[1] / "alembic/versions").glob("*.py"))
    assert f"'{DEVICE_DELETE_PERMISSION}'" in seeds


def test_viewer_cannot_delete_device_inventory():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from fastapi import HTTPException
    from app.core.auth import check_permission
    db = MagicMock()
    db.execute.return_value.fetchone.side_effect = [SimpleNamespace(role="viewer"), None, (1,)]
    with pytest.raises(HTTPException) as error:
        check_permission(user_id="user_1", workspace_id=str(WS), credentials=None, db=db,
                         permission=DEVICE_DELETE_PERMISSION)
    assert error.value.status_code == 403


def test_retention_prunes_silent_devices_but_keeps_recent_hook_evidence(database):
    silent, hooked, fresh = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    old = datetime.now(timezone.utc) - INVENTORY_RETENTION - timedelta(days=1)
    with Session(database) as db:
        for device in (silent, hooked):
            ingest_scan(scan(device), str(WS), db)
        db.query(DiscoveredAgent).filter(DiscoveredAgent.device_id.in_([silent, hooked])).update(
            {"last_seen_at": old}, synchronize_session=False)
        db.query(DiscoveredAgent).filter(DiscoveredAgent.device_id == hooked).update(
            {"hook_observed_at": datetime.now(timezone.utc)}, synchronize_session=False)
        db.query(DiscoveryScan).update({"started_at": old}, synchronize_session=False)
        db.commit()
        ingest_scan(scan(fresh), str(WS), db)  # retention runs on the next ingest for the workspace
        devices = {r.device_id for r in db.query(DiscoveredAgent).filter(DiscoveredAgent.device_id.isnot(None))}
        assert devices == {hooked, fresh}
        # The hooked row still references its old scan, so that scan stays; the silent device's does not.
        assert db.query(DiscoveryScan).filter(DiscoveryScan.started_at == old).count() == 1
