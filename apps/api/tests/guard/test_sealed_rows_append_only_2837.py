"""#2837 guard: nothing may change a hashed column of a sealed ``guard_audit_events`` row.

Two layers:
- a static scan of every raw ``UPDATE guard_audit_events`` in ``app/``: statements that set a hashed
  column must be restricted to unsealed (``lifecycle_state = 'accepted'``) rows;
- ``sealed_row_guard`` (autouse for tests/guard): a ``before_flush`` hook that fails any test whose code
  modifies a hashed attribute of an ORM ``GuardAuditEvent`` that was loaded already sealed.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, make_transient_to_detached

from app.modules.guard.audit_chain import HASHED_FIELDS_V3
from app.modules.guard.models import GuardAuditEvent

APP = Path(__file__).resolve().parents[2] / "app"
_UPDATE = re.compile(r"UPDATE\s+guard_audit_events\s+SET\s+(.*?)\s+WHERE\s+(.*?)(?:\"\"\"|\"\s*\)|$)",
                     re.IGNORECASE | re.DOTALL)
_ORM_BULK = re.compile(r"update\(\s*GuardAuditEvent\b|GuardAuditEvent\)\s*\.\s*(?:filter|where)[^\n]*\.update\(")


def _sealed_hashed_changes(obj: GuardAuditEvent) -> list[str]:
    state = inspect(obj)
    if not state.persistent or not state.committed_state.get("entry_hash", obj.entry_hash):
        return []
    changed = []
    for name in HASHED_FIELDS_V3:
        if name == "entry_hash":
            continue
        hist = state.attrs[name].history
        if hist.has_changes() and list(hist.added) != list(hist.deleted):
            changed.append(name)
    return changed


@pytest.fixture(autouse=True)
def sealed_row_guard():
    def check(session, _ctx, _instances):
        for obj in list(session.dirty):
            if isinstance(obj, GuardAuditEvent):
                changed = _sealed_hashed_changes(obj)
                assert not changed, f"hashed columns {changed} modified on sealed guard_audit_events row {obj.id}"

    event.listen(Session, "before_flush", check)
    try:
        yield
    finally:
        event.remove(Session, "before_flush", check)


def test_raw_updates_only_touch_hashed_columns_of_unsealed_rows():
    hashed = set(HASHED_FIELDS_V3) - {"id", "workspace_id"}
    found = 0
    for path in APP.rglob("*.py"):
        for set_clause, where in _UPDATE.findall(path.read_text()):
            found += 1
            columns = set(re.findall(r"(\w+)\s*=", set_clause)) & hashed
            sealed_ok = "lifecycle_state = 'accepted'" in where
            assert not columns or sealed_ok, (
                f"{path.relative_to(APP)} updates hashed columns {sorted(columns)} without restricting to "
                "unsealed (accepted) rows")
    assert found >= 3, "scan found no UPDATE statements: the pattern is stale"


def test_no_bulk_orm_update_of_audit_events():
    offenders = [str(p.relative_to(APP)) for p in APP.rglob("*.py") if _ORM_BULK.search(p.read_text())]
    assert offenders == []


def _persistent(entry_hash: str | None) -> GuardAuditEvent:
    """A loaded-looking row (persistent, nothing flushed): no database needed."""
    obj = GuardAuditEvent(id=uuid.uuid4(), workspace_id=uuid.uuid4(), ai_tool="claude_code",
                          decision="allowed", entry_hash=entry_hash)
    make_transient_to_detached(obj)
    Session().add(obj)
    return obj


def test_guard_rejects_hashed_column_change_on_sealed_row():
    sealed = _persistent("a" * 64)
    assert _sealed_hashed_changes(sealed) == []
    sealed.tokens_before = 5
    sealed.cost_usd_after = 0.01
    assert _sealed_hashed_changes(sealed) == ["cost_usd_after", "tokens_before"]


def test_guard_allows_unhashed_and_unsealed_changes():
    sealed = _persistent("a" * 64)
    sealed.share_token_hash = "t" * 64  # not in the v3 hash
    sealed.archive_segment_id = uuid.uuid4()  # retention pointer, not hashed
    assert _sealed_hashed_changes(sealed) == []
    accepted = _persistent(None)  # accepted (unsealed) gateway row is finalized before sealing
    accepted.tokens_before = 5
    assert _sealed_hashed_changes(accepted) == []
