"""Opt-in scan sync (#2697): consent, no-secret payload, retry/recovery, drift, withdrawal."""

import io
import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from conduct_cli.guard_commands import inventory, shared, watch
from conduct_cli.scan_sync import cli, payload, service, state
from conduct_cli.scan_sync.constants import FIELDS_VERSION, MAX_ATTEMPTS

CANARY = "synthetic-" + "canary-" + "value"
TOKEN = "cond_agt_" + "synthetic"
WORKSPACE = "11111111-1111-4111-8111-111111111111"
INSTALL = "a" * 64


def report(*installations, status="complete"):
    return {
        "schema_version": 2, "device_id": "22222222-2222-4222-8222-222222222222", "status": status,
        "errors": ["config_unreadable", CANARY], "config_only": False,
        "agents": [{
            "installation_id": identity, "framework": "codex", "name": CANARY, "source": "/home/" + CANARY,
            "detection": "installed",
            "evidence": {"signals": ["tool_installation", CANARY], "hooks_configured": True, "command": CANARY,
                         "conduct_named_mcp_server": True,
                         "mcp_servers": [{"id": "b" * 64, "name": "sk-" + CANARY, "scope": "user",
                                          "transport": "stdio", "env": {"KEY": CANARY}}]},
        } for identity in installations],
    }


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return Response(json.dumps(outcome).encode())


def http_error(code):
    return urllib.error.HTTPError("https://example.invalid", code, "error", {}, io.BytesIO(b"{}"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"workspace_id": WORKSPACE, "agent_token": TOKEN, "api_url": "https://api.example.invalid"}))
    monkeypatch.setattr(shared, "CONFIG_PATH", config)
    monkeypatch.setattr(inventory, "collect", lambda *a, **k: report(INSTALL))
    monkeypatch.setattr(watch, "_is_watch_running", lambda: (False, None))
    return SimpleNamespace(home=home, config=config)


def consent(workspace=WORKSPACE):
    data = state.load()
    state.grant(data, workspace)
    state.save(data)


def test_payload_is_an_allowlist_with_no_secrets_paths_or_unknown_keys():
    body = payload.sanitize(report(INSTALL, INSTALL, "not-a-hash"), "cli")
    text = json.dumps(body)
    assert CANARY not in text and "/home" not in text
    assert body["errors"] == ["config_unreadable"]
    assert body["agents"] == [{
        "installation_id": INSTALL, "framework": "codex", "detection": "installed",
        "evidence": {"signals": ["tool_installation"], "hooks_configured": True,
                     "mcp_servers": [{"id": "b" * 64, "name": "redacted", "scope": "user",
                                      "transport": "stdio", "disabled": False}]},
    }]


def test_drift_compares_only_synced_fields():
    first = payload.snapshot(payload.sanitize(report(INSTALL, "c" * 64), "cli"))
    changed = report(INSTALL, "d" * 64)
    changed["agents"][0]["evidence"]["hooks_configured"] = False
    second = payload.snapshot(payload.sanitize(changed, "cli"))
    assert payload.drift(None, second) is None
    assert payload.drift(first, second) == {"added": 1, "removed": 1, "changed": 1}


@pytest.mark.parametrize("setup,code", [
    (lambda h: h.config.write_text("{}"), "not_signed_in"),
    (lambda h: None, "consent_required"),
    (lambda h: consent("33333333-3333-4333-8333-333333333333"), "workspace_changed"),
])
def test_no_upload_without_account_consent_or_matching_workspace(home, setup, code):
    setup(home)
    opener = Opener()
    with pytest.raises(service.SyncError) as error:
        service.sync_once("cli", opener=opener, sleep=lambda s: None)
    assert error.value.code == code and opener.requests == []


def test_consent_is_invalidated_by_a_new_field_list(home):
    consent()
    data = state.load()
    data["consent"]["fields_version"] = FIELDS_VERSION - 1
    assert state.consented_workspace(data) is None


def test_bounded_retry_offline_recovery_and_replay_key(home):
    consent()
    sleeps = []
    offline = Opener(*[urllib.error.URLError("down")] * MAX_ATTEMPTS)
    with pytest.raises(service.SyncError) as error:
        service.sync_once("cli", opener=offline, sleep=sleeps.append)
    assert error.value.code == "offline" and len(offline.requests) == MAX_ATTEMPTS
    assert sleeps == [1.0, 2.0]
    bodies = {request.data for request in offline.requests}
    assert len(bodies) == 1  # identical body and sync_id on every retry
    data = state.load()
    assert data["consecutive_failures"] == 1 and data["pending_since"] and "snapshot" not in data
    flaky = Opener(http_error(503), {"agents": []})
    result = service.sync_once("cli", opener=flaky, sleep=lambda s: None)
    assert result["recovered"]["failed_attempts"] == 1 and result["drift"] is None
    sent = json.loads(flaky.requests[1].data)
    assert sent["sync_id"] == json.loads(flaky.requests[0].data)["sync_id"]
    assert flaky.requests[0].get_header("Authorization") == "Bearer " + TOKEN
    assert flaky.requests[0].full_url == "https://api.example.invalid/guard/discover/scan"
    assert state.load()["consecutive_failures"] == 0 and state.freshness(state.load()) == "fresh"


def test_permission_errors_are_not_retried(home):
    consent()
    opener = Opener(http_error(403))
    with pytest.raises(service.SyncError) as error:
        service.sync_once("cli", opener=opener, sleep=lambda s: pytest.fail("no retry"))
    assert error.value.code == "not_authorized" and len(opener.requests) == 1


def test_drift_after_baseline_and_partial_scans_do_not_reset_it(home, monkeypatch):
    consent()
    service.sync_once("cli", opener=Opener({}), sleep=lambda s: None)
    monkeypatch.setattr(inventory, "collect", lambda *a, **k: report(status="partial"))
    partial = Opener({})
    assert service.sync_once("cli", opener=partial, sleep=lambda s: None)["drift"] is None
    assert "drift" not in json.loads(partial.requests[0].data)
    monkeypatch.setattr(inventory, "collect", lambda *a, **k: report("c" * 64))
    complete = Opener({})
    assert service.sync_once("cli", opener=complete, sleep=lambda s: None)["drift"] == {"added": 1, "removed": 1, "changed": 0}
    assert json.loads(complete.requests[0].data)["drift"] == {"added": 1, "removed": 1, "changed": 0}


def test_stop_withdraws_without_network_and_stops_monitoring(home, monkeypatch, capsys):
    consent()
    service.sync_once("cli", opener=Opener({}), sleep=lambda s: None)
    stopped = []
    monkeypatch.setattr(service, "stop_monitor", lambda: stopped.append(1) or 4321)
    assert cli.main(["--stop"]) == 0
    assert stopped and state.consented_workspace(state.load()) is None
    assert WORKSPACE in state.load()["synced_workspaces"]
    assert "--forget" in capsys.readouterr().out
    with pytest.raises(service.SyncError):
        service.sync_once("watch", opener=Opener(), sleep=lambda s: None)


def test_forget_withdraws_first_then_deletes_this_device(home):
    consent()
    service.sync_once("cli", opener=Opener({}), sleep=lambda s: None)
    opener = Opener({"deleted_findings": 1, "deleted_scans": 2})
    result = service.forget(opener=opener, sleep=lambda s: None)
    assert opener.requests[0].get_method() == "DELETE"
    assert opener.requests[0].full_url.endswith("/guard/discover/devices/" + inventory.device_id())
    assert result["deleted_findings"] == 1 and result["other_workspaces"] == []
    data = state.load()
    assert data["consent"] is None and "snapshot" not in data


def test_forget_still_withdraws_when_the_server_is_unreachable(home, monkeypatch, capsys):
    consent()
    monkeypatch.setattr(service, "request", lambda *a, **k: (_ for _ in ()).throw(service.SyncError("offline")))
    assert cli.main(["--forget"]) == 1
    assert state.consented_workspace(state.load()) is None
    assert "bounded retries" in capsys.readouterr().err


def test_first_sync_shows_fields_and_refuses_without_agreement(home, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    called = []
    monkeypatch.setattr(service, "sync_once", lambda *a, **k: called.append(1))
    assert cli.main([]) == 1
    out = capsys.readouterr()
    assert "installation_id" in out.out and "No file contents" in out.out and "not proof" in out.out
    assert called == [] and state.consented_workspace(state.load()) is None


def test_preview_sends_nothing_and_prints_the_exact_payload(home, monkeypatch, capsys):
    monkeypatch.setattr(service, "request", lambda *a, **k: pytest.fail("network"))
    assert cli.main(["--preview"]) == 0
    out = capsys.readouterr().out
    assert INSTALL in out and CANARY not in out and TOKEN not in out


def test_watch_start_requires_consent_and_loop_uses_consented_sync(home, monkeypatch, capsys):
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("daemon must not start"))
    watch.cmd_guard_watch(SimpleNamespace(status=False, stop=False))
    assert "conduct scan sync --monitor" in capsys.readouterr().out

    def stop(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr("time.sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        watch._watch_loop()
    assert "Sync skipped: consent_required" in capsys.readouterr().out


def test_switching_workspace_needs_new_consent_and_a_new_drift_baseline(home, monkeypatch, capsys):
    other = "33333333-3333-4333-8333-333333333333"
    consent()
    service.sync_once("cli", opener=Opener({}), sleep=lambda s: None)
    home.config.write_text(json.dumps({"workspace_id": other, "agent_token": TOKEN, "api_url": "https://api.example.invalid"}))
    assert cli.main([]) == 1
    assert "selected workspace changed" in capsys.readouterr().err
    monkeypatch.setattr(service, "request", lambda *a, **k: {})
    assert cli.main(["--yes"]) == 0
    assert "baseline recorded" in capsys.readouterr().out
    data = state.load()
    assert state.consented_workspace(data) == other and data["synced_workspaces"] == [WORKSPACE, other]


def test_monitor_starts_after_consent_even_when_offline(home, monkeypatch):
    monkeypatch.setattr(service, "request", lambda *a, **k: (_ for _ in ()).throw(service.SyncError("offline")))
    started = []
    monkeypatch.setattr(watch, "cmd_guard_watch", lambda args: started.append(args))
    assert cli.main(["--monitor", "--yes"]) == 0
    assert started and state.load()["pending_since"]
