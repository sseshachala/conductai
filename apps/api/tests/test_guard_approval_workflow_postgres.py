"""Workflow brain-block tool calls honor bound, single-use approvals (#2687).

Real PostgreSQL and the real approval service through ``ToolRunner``; only
the rule set, the MCP transport and the sandbox are fixed. A matching
``action: approval`` rule never lets the tool run by default: pending is an
explicit ``[approval_pending]`` result with an id and link, an identical call
after approval runs once, and replay, changed arguments, another requester,
another tenant, a stale policy or an expired approval never run it. Storage
errors deny.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.modules.guard.models import GuardApprovalRequest, GuardPolicyCache
from app.runtime.blocks import brain_approval
from app.runtime.blocks.brain_tools import ToolRunner
from tests.test_guard_approval_surfaces_postgres import _approve_latest, db_factory  # noqa: F401

RULE = {"rule_id": "wf-approval", "match_mcp_server": "github", "match_tool": "delete_repo",
        "action": "approval", "message": "repo deletes need approval"}
SHELL_RULE = {"rule_id": "wf-shell-approval", "match_tool": "shell", "match_pattern": "deploy",
              "action": "approval", "message": "deploys need approval"}
ARGS = {"repo": "acme/api"}


@pytest.fixture
def wf(db_factory, monkeypatch):  # noqa: F811
    """Factory for (workspace, workflow, run) rows plus fixed rules and transport."""
    from app.modules.guard.routers import mcp as guard_mcp
    from app.runtime.integrations import mcp_client

    calls: list[dict] = []
    shell: list[dict] = []
    monkeypatch.setattr(guard_mcp, "_get_rules", lambda _db, _ws, persona="agent": [RULE, SHELL_RULE])
    monkeypatch.setattr(mcp_client, "call_tool",
                        lambda url, token, tool, args, transport="auto": calls.append(args) or {"ok": True})
    runs: list[uuid.UUID] = []

    def make(ws: str | None = None, triggered_by: str | None = "user_alice") -> SimpleNamespace:
        # Raw SQL: some unit tests leak a MagicMock into sys.modules["app.models.run"].
        ws = ws or db_factory.workspace()
        flow_id, version_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        with db_factory() as db:
            db.execute(text("INSERT INTO workflows (id, workspace_id, name, default_mode, created_at, updated_at) "
                            "VALUES (:id, :ws, 'approval-wf', 'dag', now(), now())"), {"id": flow_id, "ws": ws})
            db.execute(text("INSERT INTO workflow_versions (id, workflow_id, graph, created_at) "
                            "VALUES (:id, :wf, '{}'::jsonb, now())"), {"id": version_id, "wf": flow_id})
            db.execute(text("INSERT INTO runs (id, workflow_version_id, workspace_id, triggered_by, status, state, "
                            "created_at, attempt_count) VALUES (:id, :v, :ws, :t, 'running', '{}'::jsonb, now(), 0)"),
                       {"id": run_id, "v": version_id, "ws": ws, "t": triggered_by})
            db.commit()
        runs.append(run_id)
        return SimpleNamespace(ws=ws, workflow_id=str(flow_id), run_id=str(run_id))

    make.calls, make.shell = calls, shell
    yield make
    with db_factory() as db:
        for run_id in runs:
            db.execute(text(
                "DELETE FROM workflows WHERE id IN (SELECT wv.workflow_id FROM workflow_versions wv "
                "JOIN runs r ON r.workflow_version_id = wv.id WHERE r.id = :id)"), {"id": run_id})
        db.commit()


def _runner(factory, target, events: list | None = None, shell: list | None = None) -> ToolRunner:
    db = factory()
    r = SimpleNamespace(
        db=db, workspace_id=target.ws, run_id=target.run_id, block_id="brain-1",
        workflow_id=target.workflow_id, user_email="alice@example.com", playbook_slug="wf",
        state={"__guard_enabled": True},
        emit=lambda _db, _run, _block, kind, payload: (events if events is not None else []).append(
            (kind, payload)),
        dispatch_with_creds=lambda name, args: (shell if shell is not None else []).append(args) or "ok",
    )
    runner = ToolRunner(r, require_tests_pass=False)
    runner._mcp_server_cache = {"github": SimpleNamespace(url="https://gh.mcp.test",
                                                          encrypted_auth=None, transport="auto")}
    return runner


def _call(factory, target, args=None, name="github__delete_repo", events=None, shell=None):
    runner = _runner(factory, target, events, shell)
    try:
        return runner.run(SimpleNamespace(name=name, input=dict(args or ARGS)), 1)
    finally:
        runner.r.db.close()


def _rows(factory, ws: str) -> list[GuardApprovalRequest]:
    with factory() as db:
        return (db.query(GuardApprovalRequest).filter(GuardApprovalRequest.workspace_id == uuid.UUID(ws))
                .order_by(GuardApprovalRequest.created_at).all())


def test_pending_is_explicit_then_identical_call_runs_once(db_factory, wf):  # noqa: F811
    target = wf()
    events: list = []
    result, held = _call(db_factory, target, events=events)
    assert held and result.startswith("[approval_pending] PENDING approval") and not wf.calls
    (row,) = _rows(db_factory, target.ws)
    assert str(row.id) in result and "decide:" in result and "retry" in result
    assert (row.surface, row.requester_actor, row.session_id) == (
        "workflow-agent", "user:user_alice", target.run_id)
    assert row.requester_agent_ident == f"workflow:{target.workflow_id}"
    assert ("brain_tool_call", {"tool": "github__delete_repo", "approval": "pending",
                                "approval_request_id": str(row.id), "guard_rule": "wf-approval",
                                "turn": 1}) in events
    assert _call(db_factory, target)[0] == result  # pending reused, approvers not paged again
    assert len(_rows(db_factory, target.ws)) == 1

    _approve_latest(db_factory, target.ws)
    result, held = _call(db_factory, target)
    assert not held and wf.calls == [ARGS]
    replay, held = _call(db_factory, target)  # consumed: replay needs a new approval
    assert held and replay.startswith("[approval_pending]") and wf.calls == [ARGS]
    assert [r.consumed_at is not None for r in _rows(db_factory, target.ws)] == [True, False]


def test_changed_arguments_do_not_use_the_approval(db_factory, wf):  # noqa: F811
    target = wf()
    _call(db_factory, target)
    _approve_latest(db_factory, target.ws)
    result, held = _call(db_factory, target, args={"repo": "acme/web"})
    assert held and result.startswith("[approval_pending]") and not wf.calls
    assert _call(db_factory, target)[1] is False and wf.calls == [ARGS]


def test_another_requester_and_another_tenant_cannot_use_it(db_factory, wf):  # noqa: F811
    target = wf()
    _call(db_factory, target)
    _approve_latest(db_factory, target.ws)
    other_user = wf(ws=target.ws, triggered_by="user_mallory")
    assert _call(db_factory, other_user)[0].startswith("[approval_pending]")
    other_tenant = wf(triggered_by="user_alice")
    assert _call(db_factory, other_tenant)[0].startswith("[approval_pending]")
    assert not wf.calls
    assert _call(db_factory, target)[1] is False and wf.calls == [ARGS]


def test_unattended_run_is_bound_to_its_workflow(db_factory, wf):  # noqa: F811
    target = wf(triggered_by="schedule")
    _call(db_factory, target)
    (row,) = _rows(db_factory, target.ws)
    assert row.requester_actor == f"workflow:{target.workflow_id}" and row.requester_user_id is None
    _approve_latest(db_factory, target.ws)
    other_workflow = wf(ws=target.ws, triggered_by="schedule")
    assert _call(db_factory, other_workflow)[0].startswith("[approval_pending]") and not wf.calls
    assert _call(db_factory, target)[1] is False and wf.calls == [ARGS]


def test_expired_and_stale_policy_approvals_are_not_honored(db_factory, wf):  # noqa: F811
    target = wf()
    _call(db_factory, target)
    req_id = _approve_latest(db_factory, target.ws)
    with db_factory() as db:
        db.query(GuardApprovalRequest).filter(GuardApprovalRequest.id == uuid.UUID(req_id)).update(
            {"timeout_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        db.commit()
    assert _call(db_factory, target)[0].startswith("[approval_pending]") and not wf.calls

    _approve_latest(db_factory, target.ws)  # approves the fresh request
    with db_factory() as db:
        db.query(GuardPolicyCache).filter(GuardPolicyCache.workspace_id == uuid.UUID(target.ws),
                                          GuardPolicyCache.persona == "agent").update({"version_hash": "v2"})
        db.commit()
    assert _call(db_factory, target)[0].startswith("[approval_pending]") and not wf.calls
    assert len(_rows(db_factory, target.ws)) == 3


def test_rejected_and_revoked_deny_explicitly(db_factory, wf):  # noqa: F811
    from app.modules.guard.approval import apply_decision
    from app.modules.guard.approval_binding import revoke

    target = wf()
    _call(db_factory, target)
    with db_factory() as db:
        row = db.query(GuardApprovalRequest).filter(
            GuardApprovalRequest.workspace_id == uuid.UUID(target.ws)).one()
        apply_decision(db, row, decision="rejected", decider_email="sec@example.com",
                       decider_user_id="sec", reason="no")
    result, held = _call(db_factory, target)
    assert held and result.startswith("[approval_denied]") and "rejected" in result and not wf.calls

    shell_target = wf()
    _call(db_factory, shell_target, args={"command": "deploy prod"}, name="run_shell")
    _approve_latest(db_factory, shell_target.ws)
    with db_factory() as db:
        row = db.query(GuardApprovalRequest).filter(
            GuardApprovalRequest.workspace_id == uuid.UUID(shell_target.ws)).one()
        assert revoke(db, row, revoker_email="sec@example.com", revoker_user_id="sec", reason="changed mind")
    shell: list = []
    result = _call(db_factory, shell_target, args={"command": "deploy prod"}, name="run_shell", shell=shell)
    assert result[0].startswith("[approval_denied]") and "revoked" in result[0] and not shell


def test_builtin_tool_approval_runs_once(db_factory, wf):  # noqa: F811
    target = wf()
    shell: list = []
    args = {"command": "deploy prod"}
    pending, _ = _call(db_factory, target, args=args, name="run_shell", shell=shell)
    assert pending.startswith("[approval_pending]") and not shell
    _approve_latest(db_factory, target.ws)
    assert _call(db_factory, target, args=args, name="run_shell", shell=shell) == ("ok", False)
    assert _call(db_factory, target, args=args, name="run_shell", shell=shell)[0].startswith(
        "[approval_pending]")
    assert shell == [args]


def test_concurrent_identical_calls_run_once(db_factory, wf):  # noqa: F811
    target = wf()
    _call(db_factory, target)
    _approve_latest(db_factory, target.ws)
    barrier = threading.Barrier(6)
    results: list = []

    def worker():
        barrier.wait()
        results.append(_call(db_factory, target))

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(1 for _, held in results if not held) == 1
    assert wf.calls == [ARGS]


def test_storage_failure_denies(wf, db_factory, monkeypatch):  # noqa: F811
    target = wf()
    import app.core.database as database

    def broken():
        raise RuntimeError("db down")
    runner = _runner(db_factory, target)
    monkeypatch.setattr(database, "SessionLocal", broken)
    try:
        result, held = runner.run(SimpleNamespace(name="github__delete_repo", input=dict(ARGS)), 1)
    finally:
        runner.r.db.close()
    assert held and result.startswith("[approval_denied]") and "unavailable" in result and not wf.calls


def test_runtime_actor_never_trusts_missing_identity():
    assert brain_approval.runtime_actor("user_abc", "wf-1") == "user:user_abc"
    assert brain_approval.runtime_actor("webhook:push", "wf-1") == "workflow:wf-1"
    assert brain_approval.runtime_actor(None, None) is None
