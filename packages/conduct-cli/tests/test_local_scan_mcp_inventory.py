"""Per-server MCP inventory: client fixtures, redaction, malformed entries and precedence."""

import json
from pathlib import Path

import pytest
from conduct_cli.local_scan import cli
from conduct_cli.local_scan.constants import IssueCode, ScanStatus, SourceStatus
from conduct_cli.local_scan.mcp_inventory import (
    command_location,
    endpoint_shape,
    launcher_name,
    package_pinned,
    safe_tool_name,
)
from conduct_cli.local_scan.inventory_constants import CommandLocation, EndpointSource
from conduct_cli.local_scan.scanner import scan
from conduct_cli.mcp_client_config import managed_entry
from conduct_cli.tool_adapters import ADAPTERS

CANARY = "synthetic-private-canary-do-not-emit"
TOKEN = "sk-live-0123456789abcdefSECRET"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    return tmp_path


def source_path(tool, scope="user", project=None):
    return next(
        source.path
        for source in ADAPTERS[tool].mcp_sources(project)
        if source.scope == scope
    )


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def servers(report, framework):
    return [server for server in report.mcp_servers if server.framework == framework]


def as_dict(server):
    return json.loads(json.dumps(server, default=lambda value: value.__dict__))


def test_claude_code_scopes_settings_permissions_and_project_switches(home):
    project = home / "project"
    project.mkdir()
    write(
        source_path("claude-code", "legacy-user"),
        json.dumps(
            {
                "permissions": {
                    "allow": ["mcp__github__get_issue", "Bash(ls:*)"],
                    "deny": ["mcp__github__delete_repo"],
                    "ask": ["mcp__shared"],
                },
                "disabledMcpjsonServers": ["shared"],
            }
        ),
    )
    write(
        source_path("claude-code", "user"),
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "type": "stdio",
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-github@1.2.0"],
                        "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}"},
                    },
                    "shared": {"type": "http", "url": "https://mcp.example.invalid/mcp"},
                }
            }
        ),
    )
    write(
        source_path("claude-code", "project", project),
        json.dumps({"mcpServers": {"shared": {"command": "uvx", "args": ["tool"]}}}),
    )
    report = scan(project)
    assert report.status == ScanStatus.COMPLETE
    github, shared_user, shared_project = servers(report, "claude-code")
    assert (github.scope, github.transport.value, github.transport_evidence.value) == (
        "user", "stdio", "declared",
    )
    assert github.launcher == "npx" and github.package_version_pinned is True
    assert [kind.value for kind in github.auth_evidence] == ["env_reference"]
    permissions = github.tool_permissions
    assert permissions.status.value == "declared" and permissions.source == "client_settings"
    assert permissions.allowed_tools == ["get_issue"]
    assert permissions.denied_tools == ["delete_repo"]
    assert permissions.allows_all_tools is False
    assert github.tools_status == "not_assessed"
    assert shared_user.tool_permissions.ask_tools == ["*"]
    assert [endpoint.host_kind.value for endpoint in shared_user.endpoints] == ["dns_name"]
    assert [kind.value for kind in shared_user.auth_evidence] == ["none_declared"]
    # Project scope wins by documentation; the user reference is marked, not removed.
    assert shared_user.overridden_by_scope == "project"
    assert shared_project.overridden_by_scope is None
    assert shared_user.reference_group == shared_project.reference_group
    assert shared_user.id != shared_project.id
    assert shared_project.disabled and shared_project.disabled_source.value == "client_settings"
    assert shared_project.package_version_pinned is False
    assert report.subjects[0].cross_scope_duplicate_server_count == 1


def test_codex_tool_lists_env_reference_and_disabled_state(home):
    write(
        source_path("codex"),
        "\n".join(
            [
                "[mcp_servers.docs]",
                'command = "docs-server"',
                'enabled_tools = ["search", "read"]',
                'disabled_tools = ["delete"]',
                "[mcp_servers.api]",
                'url = "https://10.0.0.5:8443/mcp"',
                'bearer_token_env_var = "API_TOKEN"',
                "enabled = false",
                "[mcp_servers.plain]",
                'command = "plain"',
            ]
        ),
    )
    docs, api, plain = servers(scan(), "codex")
    assert docs.tool_permissions.allowed_tools == ["search", "read"]
    assert docs.tool_permissions.denied_tools == ["delete"]
    assert docs.tool_permissions.source == "server_entry"
    assert docs.launcher is None and docs.command_location == CommandLocation.BARE
    assert api.transport.value == "http" and api.transport_evidence.value == "inferred"
    assert api.disabled and api.disabled_source.value == "entry"
    endpoint, = api.endpoints
    assert (endpoint.scheme, endpoint.host_kind.value, endpoint.port_declared) == (
        "https", "private_address", True,
    )
    assert [kind.value for kind in api.auth_evidence] == ["env_reference"]
    assert plain.tool_permissions.status.value == "not_declared"
    assert plain.tool_permissions.allows_all_tools is None


def test_cursor_inline_literal_and_remote_bridge(home):
    write(
        source_path("cursor"),
        json.dumps(
            {
                "mcpServers": {
                    "remote": {
                        "url": "https://api.example.invalid/mcp?x=1",
                        "headers": {"Authorization": f"Bearer {TOKEN}"},
                    },
                    "bridge": {
                        "command": "npx",
                        "args": [
                            "mcp-remote",
                            "https://bridge.example.invalid/mcp",
                            "--header",
                            "Authorization: Bearer ${BRIDGE_TOKEN}",
                        ],
                    },
                    "conduct": managed_entry("https://api.example.invalid/guard/mcp"),
                }
            }
        ),
    )
    remote, bridge, conduct = servers(scan(), "cursor")
    assert [kind.value for kind in remote.auth_evidence] == ["inline_literal"]
    assert remote.endpoints[0].query_present and remote.endpoints[0].path_present
    # Cursor's entry format has no tool permission field: never guessed.
    assert remote.tool_permissions.status.value == "not_assessed"
    assert bridge.endpoints[0].source == EndpointSource.ARGUMENT
    assert [kind.value for kind in bridge.auth_evidence] == ["header_reference"]
    assert bridge.package_version_pinned is False
    assert conduct.conduct_managed and not bridge.conduct_managed
    assert "credential_command" in [kind.value for kind in conduct.auth_evidence]


def test_windsurf_and_copilot_permission_fields(home):
    write(
        source_path("windsurf"),
        json.dumps(
            {"mcpServers": {"w": {"serverUrl": "http://localhost:3000/sse", "disabledTools": ["x"]}}}
        ),
    )
    write(
        source_path("copilot-cli"),
        json.dumps(
            {
                "mcpServers": {
                    "all": {"type": "local", "command": "npx", "args": ["pkg"], "tools": ["*"]},
                    "some": {"type": "sse", "url": "https://h.example.invalid/sse", "tools": ["a"]},
                }
            }
        ),
    )
    report = scan()
    windsurf, = servers(report, "windsurf")
    assert windsurf.transport.value == "http"
    assert windsurf.endpoints[0].host_kind.value == "loopback"
    assert windsurf.tool_permissions.denied_tools == ["x"]
    assert windsurf.tool_permissions.allowed_tools is None
    every, some = servers(report, "copilot-cli")
    assert every.transport.value == "stdio" and every.tool_permissions.allows_all_tools
    assert some.transport.value == "sse" and some.tool_permissions.allows_all_tools is False


def test_inventory_redacts_names_values_hosts_and_home_paths(home, capsys):
    write(
        source_path("cursor"),
        json.dumps(
            {
                "mcpServers": {
                    CANARY: {
                        "command": str(home / CANARY / "server"),
                        "args": ["--token", TOKEN, CANARY],
                        "env": {"API_KEY": TOKEN, CANARY: CANARY},
                    },
                    "remote": {
                        "url": f"https://{CANARY}.invalid/{CANARY}?token={TOKEN}",
                        "headers": {"X-Api-Key": TOKEN},
                    },
                }
            }
        ),
    )
    write(
        source_path("codex"),
        "[mcp_servers.x]\n"
        f'command = "C:\\\\Users\\\\{CANARY}\\\\npx.cmd"\n'
        f'enabled_tools = ["{TOKEN}", "ghp_{"a" * 36}", "{"A1" * 20}", "ok_tool"]\n',
    )
    report = scan()
    local, remote = servers(report, "cursor")
    assert local.command_location == CommandLocation.HOME and local.launcher is None
    assert remote.endpoints[0].userinfo_present is False
    codex, = servers(report, "codex")
    assert codex.launcher == "npx" and codex.command_location == CommandLocation.HOME
    assert codex.tool_permissions.allowed_tools == ["redacted", "redacted", "redacted", "ok_tool"]
    rendered = json.dumps(report.to_dict())
    cli._render(report, "text")
    text = capsys.readouterr().out
    for output in (rendered, text):
        for private in (CANARY, TOKEN, str(home), "API_KEY", "X-Api-Key", "Users"):
            assert private not in output
    assert "MCP server inventory (from configuration; servers were not started or contacted, so offered tools are not assessed):" in text
    assert "cursor / user / ~/.cursor/mcp.json / MCP entry 2: http; https dns name; auth: inline literal" in text


def test_malformed_entries_are_reported_not_silently_clean(home):
    write(
        source_path("codex"),
        '[mcp_servers.good]\ncommand = "a"\n'
        '[mcp_servers.badlist]\ncommand = "b"\nenabled_tools = "everything"\n',
    )
    write(
        source_path("cursor"),
        json.dumps({"mcpServers": {"scalar": 3, "nocommand": {"env": {}}, "ok": {"command": "c"}}}),
    )
    write(source_path("windsurf"), json.dumps({"mcpServers": ["not", "a", "map"]}))
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    good, badlist = servers(report, "codex")
    assert good.evidence_status.value == "observed_from_config"
    assert badlist.evidence_status.value == "invalid_entry"
    assert badlist.tool_permissions.status.value == "not_assessed"
    scalar, nocommand, ok = servers(report, "cursor")
    assert scalar.evidence_status.value == nocommand.evidence_status.value == "invalid_entry"
    assert ok.evidence_status.value == "observed_from_config"
    assert not servers(report, "windsurf")
    codes = [(issue.code, issue.source) for issue in report.issues]
    assert codes.count((IssueCode.INVALID_SERVER_ENTRY, "config.toml")) == 1
    assert codes.count((IssueCode.INVALID_SERVER_ENTRY, "mcp.json")) == 2
    assert (IssueCode.INVALID_SERVER_MAP, "mcp_config.json") in codes
    codex_subject = next(s for s in report.subjects if s.framework == "codex")
    assert codex_subject.configuration_sources[0].status == SourceStatus.PARTIAL


def test_ids_are_stable_across_scans_and_json_is_additive(home):
    write(source_path("cursor"), json.dumps({"mcpServers": {"a": {"command": "x"}}}))
    first, second = scan().to_dict(), scan().to_dict()
    assert first["mcp_servers"][0]["id"] == second["mcp_servers"][0]["id"]
    assert first["mcp_servers"][0]["id"].startswith("mcp-")
    assert first["schema_version"] == 1
    for key in ("subjects", "findings", "issues", "limitations"):
        assert key in first


@pytest.mark.parametrize(
    "command, location, launcher",
    [
        ("npx", CommandLocation.BARE, "npx"),
        ("NPX.CMD", CommandLocation.BARE, "npx"),
        ("C:\\Program Files\\nodejs\\npx.cmd", CommandLocation.ABSOLUTE, "npx"),
        ("C:\\Users\\someone\\tools\\uvx.exe", CommandLocation.HOME, "uvx"),
        ("C:/Users/someone/server.bat", CommandLocation.HOME, None),
        ("\\\\fileserver\\share\\server.exe", CommandLocation.ABSOLUTE, None),
        ("/usr/local/bin/python3.11", CommandLocation.ABSOLUTE, "python3"),
        ("/home/someone/bin/node", CommandLocation.HOME, "node"),
        ("~/bin/docker", CommandLocation.HOME, "docker"),
        ("bin\\server.ps1", CommandLocation.RELATIVE, None),
        ("./server", CommandLocation.RELATIVE, None),
    ],
)
def test_command_shape_handles_windows_and_posix_paths(home, command, location, launcher):
    assert command_location(command) == location
    assert launcher_name(command) == launcher


@pytest.mark.parametrize(
    "launcher, args, expected",
    [
        ("npx", ["-y", "pkg@1.2.3"], True),
        ("npx", ["-y", "@scope/pkg"], False),
        ("npx", ["--package", "@scope/pkg@2.0.0", "bin"], True),
        ("uvx", ["--from", "pkg==0.6", "cmd"], True),
        ("pipx", ["run", "pkg"], False),
        ("node", ["server.js"], None),
        ("npx", ["-y"], None),
    ],
)
def test_package_pinning_shape(launcher, args, expected):
    assert package_pinned(launcher, args) is expected


def test_endpoint_shape_and_tool_name_safety():
    shape = endpoint_shape("http://user:pw@[::1]:9/x?y=1", EndpointSource.URL)
    assert shape.host_kind.value == "loopback" and shape.userinfo_present
    assert endpoint_shape("https://8.8.8.8", EndpointSource.URL).host_kind.value == "public_address"
    assert safe_tool_name("get_pull_request_review_comments_v2") != "redacted"
    assert safe_tool_name("cond_agt_abc") == safe_tool_name("../x") == safe_tool_name(3) == "redacted"
