"""Credential commands preserve endpoint binding and keep secrets out of config."""

import io
import json
import os
import shlex

import pytest
from conduct_cli import mcp_headers
from conduct_cli.mcp_auth_constants import MCP_REMOTE_PACKAGE, MCP_SERVER_URL_ENV
from conduct_cli.mcp_client_config import dynamic_entry, header_command, managed_entry

TOKEN = "cond_agt_synthetic_secret_canary"
ENDPOINT = "https://fixture.invalid/mcp"


@pytest.fixture
def credential_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"api_url": "https://fixture.invalid", "agent_token": TOKEN})
    )
    path.chmod(0o600)
    monkeypatch.setattr(mcp_headers, "CONFIG_PATH", path)
    return path


def test_new_mcp_configuration_has_no_credential():
    entry = managed_entry(ENDPOINT)
    assert TOKEN not in json.dumps(entry)
    assert entry["args"][:3] == ["-y", MCP_REMOTE_PACKAGE, ENDPOINT]
    assert "--header-command" in entry["args"]
    assert "--header" not in entry["args"]
    assert dynamic_entry(entry, ENDPOINT)
    assert not dynamic_entry(entry, "https://other.invalid/mcp")


def test_shell_helper_command_preserves_interpreter_path():
    executable = "/a path/with 'quotes'/python3.11"
    assert shlex.split(header_command(executable, windows=False)) == [
        executable,
        "-E",
        "-m",
        "conduct_cli.mcp_headers",
    ]
    command = header_command(r"C:\Users\Name & Other\python.exe", windows=True)
    assert command.startswith('"C:\\Users\\Name & Other\\python.exe" ')
    with pytest.raises(ValueError):
        header_command(r"C:\Users\%UNTRUSTED%\python.exe", windows=True)


def test_custom_command_is_not_claimed_as_owned():
    entry = managed_entry(ENDPOINT)
    entry["args"][4] += "; run-something-else"
    assert not dynamic_entry(entry)


def test_headers_use_current_canonical_token_and_follow_rotation(credential_file):
    assert (
        mcp_headers.credential_headers(ENDPOINT)["Authorization"] == "Bearer " + TOKEN
    )
    rotated = TOKEN + "_rotated"
    credential_file.write_text(
        json.dumps({"api_url": "https://fixture.invalid", "agent_token": rotated})
    )
    assert (
        mcp_headers.credential_headers(ENDPOINT)["Authorization"] == "Bearer " + rotated
    )


@pytest.mark.parametrize(
    "destination",
    [
        "https://other.invalid/mcp",
        "https://fixture.invalid/other",
        "https://fixture.invalid.evil/mcp",
    ],
)
def test_headers_are_not_released_to_another_destination(credential_file, destination):
    with pytest.raises(ValueError):
        mcp_headers.credential_headers(destination)


def test_helper_refuses_unbound_or_terminal_invocation(
    credential_file, monkeypatch, capsys
):
    monkeypatch.delenv(MCP_SERVER_URL_ENV, raising=False)
    assert mcp_headers.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert TOKEN not in captured.err
    monkeypatch.setenv(MCP_SERVER_URL_ENV, ENDPOINT)
    terminal = io.StringIO()
    terminal.isatty = lambda: True
    monkeypatch.setattr(mcp_headers.sys, "stdout", terminal)
    assert mcp_headers.main() == 1
    assert terminal.getvalue() == ""


def test_private_protocol_is_separate_from_diagnostics(
    credential_file, monkeypatch, capsys
):
    monkeypatch.setenv(MCP_SERVER_URL_ENV, ENDPOINT)
    assert mcp_headers.main() == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"Authorization": "Bearer " + TOKEN}
    assert captured.err == ""


@pytest.mark.skipif(
    os.name == "nt", reason="POSIX mode check; Windows uses profile ACLs"
)
def test_world_readable_store_is_rejected(credential_file):
    credential_file.chmod(0o644)
    with pytest.raises(ValueError):
        mcp_headers.credential_headers(ENDPOINT)


def test_symlinked_store_is_rejected(credential_file, tmp_path):
    link = tmp_path / "linked.json"
    try:
        link.symlink_to(credential_file)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError):
        mcp_headers.credential_headers(ENDPOINT, link)


def test_invalid_credential_does_not_reach_protocol_or_diagnostics(
    credential_file, monkeypatch, capsys
):
    credential_file.write_text(
        json.dumps(
            {"api_url": "https://fixture.invalid", "agent_token": TOKEN + "\nmalformed"}
        )
    )
    monkeypatch.setenv(MCP_SERVER_URL_ENV, ENDPOINT)
    assert mcp_headers.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert TOKEN not in captured.err


def test_malformed_deployment_does_not_print_config_or_traceback(
    credential_file, monkeypatch, capsys
):
    credential_file.write_text(
        json.dumps({"api_url": {"private": TOKEN}, "agent_token": TOKEN})
    )
    monkeypatch.setenv(MCP_SERVER_URL_ENV, ENDPOINT)
    assert mcp_headers.main() == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert TOKEN not in captured.err
    assert "Traceback" not in captured.err
