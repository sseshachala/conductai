"""#2688: a canary secret never reaches the DB, API responses, exports or logs.

One canary set is pushed through every server path that persists or returns audit
data, then every sink is scanned for the raw values. Canaries are built by
concatenation (never a real secret). Safe provenance (rule id, hashes, request
and actor correlation) must survive redaction, and the chain must still verify.
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import structlog
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.workspace_context import set_workspace_rls
from tests.test_guard_approval_surfaces_postgres import db_factory  # noqa: F401

AWS = "AKIA" + "Q" * 16
ANTHROPIC = "sk-ant-" + "api03-" + "Z" * 32
GITHUB = "ghp_" + "a" * 36
CANARIES = (AWS, ANTHROPIC, GITHUB)
BLOB = f"deploy using {AWS} then {ANTHROPIC} and {GITHUB}"
RULE_ID = "canary-rule-2688"
HOOK_SESSION = "canary-hook-session"


@pytest.fixture
def env(db_factory, monkeypatch):  # noqa: F811
    from app.core import auth
    from app.main import app
    from app.modules.guard.models import GuardConfig
    from app.modules.guard.routers import approvals_requester, events_ingest

    ws = db_factory.workspace()
    with db_factory() as db:
        db.add(GuardConfig(workspace_id=uuid.UUID(ws), invite_code=uuid.uuid4().hex[:16],
                           slug="c-" + uuid.uuid4().hex[:8]))
        db.commit()
    monkeypatch.setattr(approvals_requester, "get_clerk_user_email", lambda _uid: None)
    app.dependency_overrides[events_ingest._hook_authenticated_workspace] = lambda: (ws, "user_canary")
    app.dependency_overrides[auth.get_workspace_id] = lambda: ws
    app.dependency_overrides[auth.get_user_id] = lambda: "user_canary"
    app.dependency_overrides[auth._bearer] = lambda: None
    try:
        yield {"ws": ws, "factory": db_factory, "client": TestClient(app), "responses": []}
    finally:
        for dep in (events_ingest._hook_authenticated_workspace, auth.get_workspace_id,
                    auth.get_user_id, auth._bearer):
            app.dependency_overrides.pop(dep, None)
        with db_factory() as db:
            for table in ("guard_approval_requests", "guard_projection_intents", "guard_projection_summaries",
                          "guard_config"):
                db.execute(text(f"DELETE FROM {table} WHERE workspace_id = :ws"), {"ws": ws})
            db.commit()


def _keep(env, response):
    env["responses"].append(response.text)
    return response


def _drive_hook_ingest(env):
    client, ws = env["client"], env["ws"]
    encoded = base64.urlsafe_b64encode(BLOB.encode()).decode()
    for index, summary in enumerate((BLOB, encoded)):
        body = {
            "workspace_id": ws, "ai_tool": "claude_code", "tool_call": f"bash {GITHUB}",
            "decision": "blocked", "rule_id": RULE_ID, "rule_message": f"secret in command: {BLOB}",
            "input_summary": summary, "hook_session_id": HOOK_SESSION, "tool_use_id": f"tu-{index}",
            "blast_radius": {"command": BLOB, "api_key": AWS},
            "evaluated_rules": [{"rule_id": RULE_ID, "message": BLOB}],
        }
        if index:
            body["input_summary_encoding"] = "base64url"
        assert _keep(env, client.post("/guard/events", json=body)).status_code == 201
    usage = {"workspace_id": ws, "hook_session_id": HOOK_SESSION, "tool_use_id": "tu-1",
             "tokens_input": 10, "tokens_output": 20, "ai_tool": "claude_code",
             "execution_status": "success", "result_summary": f"output {BLOB}",
             "blast_radius": {"stderr": BLOB}}
    assert _keep(env, client.post("/guard/events/usage", json=usage)).status_code == 200


def _drive_mcp(env):
    from app.modules.guard.mcp_impls import GuardCtx, guard_check_impl, guard_check_prompt_impl

    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        ctx = GuardCtx(db=db, ws_uuid=uuid.UUID(env["ws"]), workspace_id=env["ws"], resolved_token="t",
                       clerk_user_id="user_canary", user_email="mcp@example.com", ai_tool="claude-code",
                       session_id="mcp-session")
        env["responses"].append(guard_check_impl(ctx, tool_name="bash", tool_input={"command": BLOB},
                                                 prompt=BLOB))
        env["responses"].append(guard_check_prompt_impl(ctx, prompt=BLOB * 3, model="m", provider="p"))


def _drive_gateway(env):
    from app.guard import audit
    from app.guard.policy import flatten_prompt

    body = {"messages": [{"role": "user", "content": BLOB * 4}]}
    summary = flatten_prompt(body)[:200]  # exactly what the gateway passes today
    receipt = str(uuid.uuid4())
    env["receipt"] = receipt
    audit.record(env["ws"], "user_canary", "claude-code", "anthropic", "model-x", "blocked", RULE_ID, 5,
                 body=body, response_bytes=None, prompt_summary=summary, receipt_id=receipt,
                 request_id=str(uuid.uuid4()), agent_identity_id=None,
                 result_summary=f"upstream said {BLOB}", evaluated_rules=[{"rule_id": RULE_ID, "m": BLOB}])
    request_id = str(uuid.uuid4())
    row_id = audit.insert_accepted(env["ws"], "user_canary", "claude-code", "anthropic", "model-x",
                                   request_id=request_id, body=body, prompt_summary=summary,
                                   agent_identity_id=None)
    audit.finalize(row_id, env["ws"], decision="allowed", provider="anthropic", model="model-x", body=body,
                   response_bytes=json.dumps({"content": [{"type": "text", "text": BLOB}]}).encode(),
                   duration_ms=7, result_summary=f"response {BLOB}", rule_message=BLOB,
                   evaluated_rules=[{"rule_id": RULE_ID, "m": BLOB}], user_email="gw@example.com")


def _drive_approvals(env):
    client = env["client"]
    created = _keep(env, client.post("/guard/approvals", json={
        "rule_id": RULE_ID, "rule_message": f"needs approval {BLOB}", "tool_name": f"deploy {AWS}",
        "tool_input": {"command": BLOB, "env": {"AWS_SECRET_ACCESS_KEY": BLOB}}, "surface": "claude-code"}))
    assert created.status_code == 201
    _keep(env, client.get("/guard/approvals"))
    _keep(env, client.get(f"/guard/approvals/{created.json()['id']}"))


def _drive_reads(env):
    client, ws = env["client"], env["ws"]
    now = datetime.now(timezone.utc)
    _keep(env, client.get("/guard/events", params={"limit": 200}))
    receipt = _keep(env, client.get(f"/guard/blocks/{env['receipt']}"))
    assert receipt.status_code == 200
    _keep(env, client.get(f"/guard/events/rule/{RULE_ID}/fires"))
    export = _keep(env, client.get("/guard/events/export", params={
        "since": (now - timedelta(days=1)).isoformat(), "until": (now + timedelta(days=1)).isoformat()}))
    assert export.status_code == 200
    env["export"] = export.text
    from app.modules.guard.audit_export import feed_page
    with env["factory"]() as db:
        set_workspace_rls(db, ws)
        # The feed holds back rows newer than its 60 s lag; read as if two minutes from now.
        page = feed_page(db, uuid.UUID(ws), since=now - timedelta(hours=1), now=now + timedelta(minutes=2))
    assert page["events"] if "events" in page else page
    env["responses"].append(json.dumps(page, default=str))


def _db_dump(env) -> str:
    out = []
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        for table in ("guard_audit_events", "guard_approval_requests", "guard_projection_intents",
                      "guard_projection_summaries", "guard_inbox"):
            rows = db.execute(text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE workspace_id = :ws"),
                              {"ws": env["ws"]}).fetchall()
            out.extend(r[0] for r in rows)
    return "\n".join(out)


def _leaks(blob: str) -> list[str]:
    return [c[:8] + "..." for c in CANARIES if c in blob]


def test_canary_secret_never_persisted_returned_exported_or_logged(env, caplog):
    caplog.set_level(logging.INFO)
    with structlog.testing.capture_logs() as captured:
        _drive_hook_ingest(env)
        _drive_mcp(env)
        _drive_gateway(env)
        _drive_approvals(env)
        _drive_reads(env)
    # base64 of the blob is also a leak: the encoded event must be decoded, then redacted.
    sinks = {
        "db": _db_dump(env),
        "responses": "\n".join(env["responses"]),
        "export": env["export"],
        "structlog": json.dumps(captured, default=str),
        "stdlib_logs": caplog.text,
    }
    assert {name: _leaks(value) for name, value in sinks.items()} == {name: [] for name in sinks}
    assert base64.urlsafe_b64encode(BLOB.encode()).decode() not in sinks["db"]


def test_safe_provenance_survives_redaction_and_chain_verifies(env):
    _drive_hook_ingest(env)
    _drive_mcp(env)
    _drive_gateway(env)
    _drive_approvals(env)
    from app.modules.guard.audit_retention import verify_audit_history

    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        rows = db.execute(text(
            "SELECT source, decision, rule_id, ai_tool, clerk_user_id, request_id, hook_session_id, "
            "input_summary, result_summary, entry_hash, previous_hash, policy_hash, hash_version "
            "FROM guard_audit_events WHERE workspace_id = :ws ORDER BY ts"), {"ws": env["ws"]}).fetchall()
        verdict = verify_audit_history(db, env["ws"])
    hook = [r for r in rows if r.source == "hook" and r.rule_id == RULE_ID and r.hook_session_id == HOOK_SESSION]
    assert len(hook) == 2 and all(r.decision == "blocked" and r.clerk_user_id == "user_canary" for r in hook)
    assert all("[REDACTED" in r.input_summary for r in hook)
    gateway = [r for r in rows if r.request_id]  # durable gateway rows carry the request correlation id
    assert len(gateway) == 2 and all(r.entry_hash and r.hash_version == 3 for r in gateway)
    assert any(r.result_summary and "[REDACTED" in r.result_summary for r in gateway)
    assert all(r.entry_hash for r in rows)
    assert verdict["valid"] is True and verdict["total"] == len(rows), verdict


def test_redaction_failure_fails_closed(monkeypatch):
    from app.contracts import redaction
    from app.modules.guard import audit_redaction

    def boom(_text):
        raise RuntimeError("detector unavailable")
    monkeypatch.setattr(audit_redaction, "redact_secrets", boom)
    monkeypatch.setattr(redaction, "redact_secrets", boom)
    assert audit_redaction.scrub_text(BLOB) == audit_redaction.UNAVAILABLE_PLACEHOLDER
    assert audit_redaction.scrub_json({"a": BLOB}) == {"__redacted__": "[REDACTED]"}
    assert audit_redaction.scrub_text(None) is None and audit_redaction.scrub_json(None) is None


def test_secret_cut_by_truncation_does_not_survive(env):
    """Redact-then-truncate: a credential straddling the 200/500-char cut must not leave a prefix."""
    _drive_mcp_boundary(env)


def _drive_mcp_boundary(env):
    from app.modules.guard.mcp_impls import GuardCtx, guard_check_impl

    padding = "x" * 160 + " "
    with env["factory"]() as db:
        set_workspace_rls(db, env["ws"])
        ctx = GuardCtx(db=db, ws_uuid=uuid.UUID(env["ws"]), workspace_id=env["ws"], resolved_token="t",
                       clerk_user_id="user_canary", user_email="mcp@example.com", ai_tool="claude-code",
                       session_id="mcp-session")
        guard_check_impl(ctx, tool_name="bash", tool_input={"command": padding + AWS})
    dump = _db_dump(env)
    assert AWS not in dump and AWS[:12] not in dump and "AKIAQQQQ" not in dump
