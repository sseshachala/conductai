"""verify_usage_chain must re-assert the workspace RLS setting before reading (#2837).

verify_audit_history commits, which drops SET LOCAL app.current_workspace; guard_event_usage
has FORCE RLS, so without the re-assert the usage chain saw zero rows and reported valid.
"""
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.modules.guard import audit_usage_verify


def test_usage_verify_sets_workspace_rls_before_query():
    ws = uuid4()
    db = MagicMock()
    order = []
    db.query.side_effect = lambda *a, **k: order.append("query") or MagicMock(
        **{"outerjoin.return_value.filter.return_value.order_by.return_value.yield_per.return_value": []})
    with patch("app.core.workspace_context.set_workspace_rls",
               side_effect=lambda _db, w: order.append(("rls", str(w)))):
        out = audit_usage_verify.verify_usage_chain(db, ws)
    assert order[0] == ("rls", str(ws)) and "query" in order
    assert out["total"] == 0
