"""#2688: tamper detection on the server walker and offline export verification. No database."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.modules.guard import audit_chain as ac
from app.modules.guard.audit_export import ndjson_line, serialize_event
from app.modules.guard.models import GuardAuditEvent, chain_seal

WS = "00000000-0000-0000-0000-000000000001"
START = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)  # after the append-race cutoff
CLI_PATH = Path(__file__).resolve().parents[4] / "packages/conduct-cli/src/conduct_cli/commands/audit.py"


def _events(n=5):
    out, previous = [], ""
    for i in range(n):
        ev = GuardAuditEvent(id=f"00000000-0000-0000-0000-{i + 1:012d}", workspace_id=WS, ai_tool="claude_code",
                             tool_call="bash", source="hook", decision="allowed", ts=START + timedelta(seconds=i),
                             previous_hash=previous, input_summary=f"cmd {i}")
        chain_seal(ev)
        previous = ev.entry_hash
        out.append(ev)
    return out


def _rows(events):
    return [serialize_event(e, i + 1) for i, e in enumerate(events)]


def _walk(rows):
    walker = ac.ChainWalker()
    for row in rows:
        walker.feed(row)
    return walker


def _cli():
    """Import the checkout's offline verifier (the API venv may carry an older installed conduct_cli)."""
    import sys
    src = CLI_PATH.parents[2]
    if not CLI_PATH.exists():
        pytest.skip("conduct-cli not in this checkout")
    for name in [m for m in sys.modules if m == "conduct_cli" or m.startswith("conduct_cli.")]:
        del sys.modules[name]
    sys.path.insert(0, str(src))
    try:
        return importlib.import_module("conduct_cli.commands.audit")
    finally:
        sys.path.remove(str(src))


def test_intact_chain_verifies_on_server_and_offline():
    rows = _rows(_events())
    assert _walk(rows).chained == 5
    assert _cli().verify_lines([ndjson_line(r) for r in rows])["ok"]


def _modified(rows):
    return [rows[0], {**rows[1], "decision": "blocked"}, *rows[2:]]


def _deleted(rows):
    return rows[:2] + rows[3:]


def _reordered(rows):
    return [rows[0], rows[2], rows[1], *rows[3:]]


def _broken_previous(rows):
    return [*rows[:2], {**rows[2], "previous_hash": "0" * 64}, *rows[3:]]


@pytest.mark.parametrize("tamper", [_modified, _deleted, _reordered, _broken_previous])
def test_tamper_is_detected_by_server_walker_and_offline_verifier(tamper):
    rows = tamper(_rows(_events()))
    with pytest.raises(ac.ChainBroken):
        _walk(rows)
    result = _cli().verify_lines([ndjson_line(r) for r in rows])
    assert result["ok"] is False and result["broken"]["line"] >= 2


def test_tail_truncation_is_not_visible_without_a_signed_checkpoint():
    """Documented limit: the hash chain alone cannot see a removed tail; checkpoints can."""
    rows = _rows(_events())[:3]
    assert _cli().verify_lines([ndjson_line(r) for r in rows])["ok"]
    assert _cli().verify_lines([ndjson_line(r) for r in rows], require_checkpoint=True)["ok"] is False


def test_missing_evidence_is_reported_not_passed():
    cli = _cli()
    assert cli.verify_lines([])["ok"] is False
    unchained = [ndjson_line({**r, "entry_hash": None}) for r in _rows(_events(2))]
    assert cli.verify_lines(unchained)["ok"] is False


@pytest.mark.parametrize("module,func", [("app.modules.guard.routers.verify", "verify_chain"),
                                         ("app.modules.guard.routers.events_query", "verify_audit_chain")])
def test_verify_endpoints_require_the_audit_log_permission(module, func):
    import inspect
    source = inspect.getsource(getattr(importlib.import_module(module), func))
    assert 'require_permission("platform.audit_log.view")' in source
