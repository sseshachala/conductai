"""`conduct guard approvals revoke` and lifecycle-aware `list` (#2687 slice 2).

The HTTP layer is replaced by a fake, so these run offline on every OS.
"""
from __future__ import annotations

import argparse
import io
import json
import urllib.error
from unittest.mock import patch

import pytest

from conduct_cli.guard_commands import approvals as A
from conduct_cli.guard_commands import shared as _guard_shared

_CFG = {"workspace_id": "ws-abc-123", "agent_token": "cond_agt_test", "api_url": "https://api.example.com"}


@pytest.fixture(autouse=True)
def patch_config(monkeypatch):
    monkeypatch.setattr(_guard_shared, "_require_guard_config", lambda: _CFG)
    monkeypatch.setattr(_guard_shared, "_api_url", lambda cfg: cfg["api_url"])


def _run(*argv, response=(200, {})):
    import conduct_cli.guard as g
    parser = argparse.ArgumentParser()
    guard_p, _ = g.register_guard_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["guard", "approvals", *argv])
    with patch.object(A, "_approvals_request", return_value=response) as fake:
        g.dispatch_guard(args, guard_p)
    return fake


def test_revoke_posts_reason_and_reports_success(capsys):
    row = {"id": "req-1", "rule_id": "prod-deploy", "status": "revoked",
           "revoked_by_email": "sec@example.com", "revoked_reason": "wrong window"}
    fake = _run("revoke", "req-1", "--reason", "wrong window", response=(200, row))
    method, url = fake.call_args.args
    assert method == "POST"
    assert url == "https://api.example.com/guard/approvals/req-1/revoke?workspace_id=ws-abc-123"
    assert fake.call_args.kwargs["body"] == {"reason": "wrong window"}
    assert fake.call_args.kwargs["token"] == "cond_agt_test"
    out = capsys.readouterr().out
    assert "REVOKED" in out and "req-1" in out and "sec@example.com" in out and "wrong window" in out


def test_revoke_without_reason_sends_default():
    fake = _run("revoke", "req-1", response=(200, {"id": "req-1"}))
    assert fake.call_args.kwargs["body"] == {"reason": "Revoked from the Conduct CLI"}


def test_revoke_id_is_url_quoted():
    fake = _run("revoke", "../x?y", response=(200, {"id": "x"}))
    assert "/guard/approvals/..%2Fx%3Fy/revoke?" in fake.call_args.args[1]


@pytest.mark.parametrize("status,detail,expected", [
    (404, "approval request not found", "was not found in this workspace"),
    (409, "This approval cannot be revoked (already used).", "already used"),
    (409, "This approval cannot be revoked (rejected).", "Only pending requests"),
    (403, "Missing permission", "needs approver rights (platform.approvals.decide"),
    (401, "unauthorized", "conduct login"),
    (0, "Could not reach the Conduct API. Check your connection.", "Could not reach"),
    (500, "boom", "HTTP 500: boom"),
])
def test_revoke_failures_are_explained(capsys, status, detail, expected):
    with pytest.raises(SystemExit) as exc:
        _run("revoke", "req-1", response=(status, {"detail": detail}))
    assert exc.value.code == 1
    assert expected in capsys.readouterr().err


def test_list_shows_lifecycle_states(capsys):
    items = [
        {"id": "r1", "state": "pending", "rule_id": "a", "requester_email": "dev@x.io", "surface": "cursor",
         "timeout_at": "2026-12-12T10:00:00Z"},
        {"id": "r2", "status": "approved", "consumed_at": "2026-12-12T09:00:00Z", "rule_id": "b",
         "requester_actor": "user:user_1", "surface": "workflow-agent"},
        {"id": "r3", "state": "revoked", "rule_id": "c", "revoked_by_email": "sec@x.io",
         "revoked_reason": "stale", "revoked_at": "2026-12-12T09:30:00Z", "surface": "lens"},
        {"id": "r4", "status": "timed_out", "rule_id": "d", "surface": "codex"},
    ]
    fake = _run("list", "--status", "all", response=(200, {"items": items}))
    assert "status=all" in fake.call_args.args[1] and "workspace_id=ws-abc-123" in fake.call_args.args[1]
    out = capsys.readouterr().out
    for needle in ("pending", "used 2026-12-12T09:00:00Z", "revoked 2026-12-12T09:30:00Z by sec@x.io: stale",
                   "expired", "workflow-agent", "user:user_1", "expires 2026-12-12T10:00:00Z"):
        assert needle in out
    out.encode("ascii")  # Windows consoles: plain ASCII only


def test_list_expired_maps_to_timed_out():
    fake = _run("list", "--status", "expired", response=(200, {"items": []}))
    assert "status=timed_out" in fake.call_args.args[1]


def test_list_json(capsys):
    items = [{"id": "r2", "status": "approved", "consumed_at": "t"}]
    _run("list", "--status", "used", "--json", response=(200, {"items": items}))
    assert json.loads(capsys.readouterr().out) == [{"id": "r2", "status": "approved", "consumed_at": "t",
                                                    "state": "used"}]


def test_list_permission_denied_is_explained(capsys):
    with pytest.raises(SystemExit):
        _run("list", response=(403, {"detail": "nope"}))
    assert "listing approvals needs approver rights" in capsys.readouterr().err


def test_list_empty_state(capsys):
    _run("list", "--status", "revoked", response=(200, {"items": []}))
    assert "No approvals with status=revoked." in capsys.readouterr().out


def test_request_helper_maps_http_errors(monkeypatch):
    def raise_http(*_a, **_k):
        raise urllib.error.HTTPError("u", 409, "Conflict", {}, io.BytesIO(b'{"detail": "used"}'))
    monkeypatch.setattr(A.urllib.request, "urlopen", raise_http)
    assert A._approvals_request("POST", "https://api.example.com/x", body={}, token="t") == (409, {"detail": "used"})

    def raise_url(*_a, **_k):
        raise urllib.error.URLError("down")
    monkeypatch.setattr(A.urllib.request, "urlopen", raise_url)
    assert A._approvals_request("GET", "https://api.example.com/x", token="t")[0] == 0
