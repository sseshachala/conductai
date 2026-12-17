"""latest_checkpoint must set the workspace RLS before reading guard_audit_checkpoints.

Production: a signed checkpoint existed (export bundled it) while /guard/verify/chain reported
"no signed checkpoint exists", because the verify path read the FORCE-RLS table without the
workspace set.
"""
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.modules.guard import audit_signing


def test_latest_checkpoint_sets_workspace_rls_before_query():
    ws = uuid4()
    db = MagicMock()
    order = []
    chain = MagicMock()
    chain.filter.return_value.order_by.return_value.first.return_value = None
    db.query.side_effect = lambda *a, **k: order.append("query") or chain
    with patch.object(audit_signing, "set_workspace_rls",
                      side_effect=lambda _db, w: order.append(("rls", str(w)))):
        assert audit_signing.latest_checkpoint(db, ws) is None
    assert order[0] == ("rls", str(ws)) and "query" in order
