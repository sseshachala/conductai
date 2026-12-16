from types import SimpleNamespace

from conduct_cli.commands import playbooks as cli


def test_install_all_forwards_authenticated_token_to_every_install(monkeypatch):
    installed = []
    token = "cond_agt_test"

    monkeypatch.setattr(
        cli,
        "_require_auth",
        lambda _args: ("https://api.example.test", "workspace-id", token),
    )
    monkeypatch.setattr(cli, "cmd_install", installed.append)

    cli.cmd_install_all(
        SimpleNamespace(project="Smoke Test", repo="owner/repo", input=[])
    )

    assert [args.slug for args in installed] == cli._ALL_SLUGS
    assert all(args.server == "https://api.example.test" for args in installed)
    assert all(args.workspace == "workspace-id" for args in installed)
    assert all(args.token == token for args in installed)


def test_install_repo_flag_satisfies_required_repo_input(monkeypatch):
    posted = []

    def fake_req(method, url, _hdrs, body=None):
        if method == "GET":
            return {"name": "Autopilot", "icon": "", "requires_repo": True, "inputs": {"repo": {}}}
        posted.append(body)
        return {"id": "wf-1", "name": body["name"]}

    monkeypatch.setattr(cli, "_require_auth", lambda _args: ("https://api.example.test", "ws", "tok"))
    monkeypatch.setattr(cli.api, "req", fake_req)

    cli.cmd_install(SimpleNamespace(slug="autopilot_full", repo="owner/repo", input=[], project=None, name=None))

    assert posted[0]["inputs"]["repo"] == "owner/repo"


# ── --gateway-profile (#2170) ─────────────────────────────────────────

import pytest  # noqa: E402

PROFILES = [
    {"id": "p-opus", "name": "Opus", "cond_code": "abc123", "status": "published"},
    {"id": "p-draft", "name": "Draft", "cond_code": "zzz999", "status": "draft"},
]


def _fake_api(monkeypatch, profiles):
    calls = []

    def fake_req(method, url, _hdrs, body=None):
        calls.append((method, url, body))
        if url.endswith("/gateway-profiles-v2"):
            return profiles
        if method == "GET":
            return {"name": "Autopilot", "icon": "", "inputs": {}}
        return {"id": "wf-1", "name": body["name"]} if method == "POST" else {}

    monkeypatch.setattr(cli, "_require_auth", lambda _args: ("https://api.example.test", "ws", "tok"))
    monkeypatch.setattr(cli.api, "req", fake_req)
    return calls


def _install(profile):
    cli.cmd_install(SimpleNamespace(slug="incident_responder", repo=None, input=[], project=None,
                                    name=None, gateway_profile=profile))


@pytest.mark.parametrize("value", ["auto", "p-opus", "abc123", "Opus"])
def test_install_pins_the_named_published_profile(monkeypatch, value):
    calls = _fake_api(monkeypatch, PROFILES)
    _install(value)
    assert ("PUT", "https://api.example.test/workflows/wf-1", {"gateway_profile_id": "p-opus"}) in calls


def test_install_refuses_a_draft_profile_before_creating_the_agent(monkeypatch):
    calls = _fake_api(monkeypatch, PROFILES)
    with pytest.raises(SystemExit):
        _install("zzz999")
    assert not any(m == "POST" for m, _, _ in calls)


@pytest.mark.parametrize("profiles", [[], PROFILES + [{**PROFILES[0], "id": "p-2", "name": "Sonnet"}]])
def test_auto_needs_exactly_one_published_profile(monkeypatch, capsys, profiles):
    _fake_api(monkeypatch, profiles)
    with pytest.raises(SystemExit):
        _install("auto")
    assert "Gateway profile:" in capsys.readouterr().err


def test_install_without_flag_does_not_pin(monkeypatch):
    calls = _fake_api(monkeypatch, PROFILES)
    _install(None)
    assert not any(m == "PUT" for m, _, _ in calls)


def test_install_all_resolves_auto_once_and_forwards_the_id(monkeypatch):
    calls = _fake_api(monkeypatch, PROFILES)
    installed = []
    monkeypatch.setattr(cli, "cmd_install", installed.append)
    cli.cmd_install_all(SimpleNamespace(project="SmokeTest", repo="o/r", input=[], gateway_profile="auto"))
    assert {a.gateway_profile for a in installed} == {"p-opus"}
    assert sum(url.endswith("/gateway-profiles-v2") for _, url, _ in calls) == 1
