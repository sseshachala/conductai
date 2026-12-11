"""Declared tool authority: PERM rules, unknown handling, heuristics and redaction."""

import json
import sys
from pathlib import Path

import pytest
from conduct_cli.local_scan import cli
from conduct_cli.local_scan.constants import Rule, ScanStatus
from conduct_cli.local_scan.permission_analysis import risk_categories
from conduct_cli.local_scan.scanner import scan
from conduct_cli.tool_adapters import ADAPTERS

CANARY = "synthetic-private-canary-do-not-emit"
TOKEN = "sk-live-0123456789abcdefSECRET"
SIBLING = ".json beside configured tool root"
PERM_RULES = {
    Rule.ALL_TOOLS_PRE_APPROVED,
    Rule.CROSS_SERVER_WILDCARD,
    Rule.EXCESSIVE_AUTHORITY,
    Rule.HIGH_RISK_TOOLS_UNAPPROVED,
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    return tmp_path


def write(tool, content, scope="user", project=None):
    path = next(
        source.path
        for source in ADAPTERS[tool].mcp_sources(project)
        if source.scope == scope
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")


def claude(allow=(), deny=(), ask=(), mode=None, servers=("github",)):
    permissions = {"allow": list(allow), "deny": list(deny), "ask": list(ask)}
    if mode is not None:
        permissions["defaultMode"] = mode
    write("claude-code", {"permissions": permissions}, scope="legacy-user")
    write(
        "claude-code",
        {"mcpServers": {name: {"command": "npx", "args": ["pkg@1.0.0"]} for name in servers}},
    )


def perm_rules(report):
    return sorted(
        finding.rule_id.value for finding in report.findings if finding.rule_id in PERM_RULES
    )


def client(report, framework):
    return next(item for item in report.tool_authority.clients if item.framework == framework)


def server_authority(report, framework):
    return [item for item in report.tool_authority.servers if item.framework == framework]


# PERM-001: every tool of a server pre-approved without deny/ask.


@pytest.mark.parametrize("rule", ["mcp__github", "mcp__github__*"])
def test_server_wide_pre_approval_is_perm_001(home, rule):
    claude(allow=[rule])
    report = scan()
    assert report.status == ScanStatus.COMPLETE
    assert perm_rules(report) == ["PERM-001"]
    finding = next(f for f in report.findings if f.rule_id == Rule.ALL_TOOLS_PRE_APPROVED)
    assert (finding.source, finding.scope, finding.server_index) == (SIBLING, "user", 1)
    authority, = server_authority(report, "claude-code")
    assert (authority.grant.value, authority.tool_scope.value) == ("pre_approved", "all_tools")
    assert authority.recommendations[0].value == "list_tools_instead_of_wildcard"
    assert client(report, "claude-code").authority_level.value == "broad"


@pytest.mark.parametrize(
    "extra", [{"ask": ["mcp__github__delete_repo"]}, {"deny": ["mcp__github__delete_repo"]}]
)
def test_server_wide_pre_approval_with_ask_or_deny_is_not_flagged(home, extra):
    claude(allow=["mcp__github"], **extra)
    report = scan()
    assert not perm_rules(report)
    authority, = server_authority(report, "claude-code")
    assert {"ask_rules", "deny_rules"} & {control.value for control in authority.controls}
    assert client(report, "claude-code").authority_level.value == "not_restricted"


def test_exposed_wildcard_without_auto_approval_is_not_a_finding(home):
    # Copilot CLI `tools: ["*"]` exposes tools; the client still prompts by default.
    write("copilot-cli", {"mcpServers": {"all": {"command": "npx", "args": ["p"], "tools": ["*"]}}})
    report = scan()
    assert not perm_rules(report)
    authority, = server_authority(report, "copilot-cli")
    assert (authority.grant.value, authority.tool_scope.value) == ("exposed", "all_tools")
    summary = client(report, "copilot-cli")
    assert summary.approval_mode.value == "not_assessed"
    assert summary.authority_level.value == "not_restricted" and summary.servers_all_tools == 1


# PERM-002: cross-server wildcard allow.


@pytest.mark.parametrize("rule", ["mcp__*", "mcp__*__read", "mcp__"])
def test_cross_server_wildcard_is_perm_002(home, rule):
    claude(allow=[rule])
    report = scan()
    assert perm_rules(report) == ["PERM-002"]
    finding = next(f for f in report.findings if f.rule_id == Rule.CROSS_SERVER_WILDCARD)
    assert (finding.source, finding.scope, finding.server_index) == ("settings.json", "legacy-user", None)
    assert client(report, "claude-code").cross_server_wildcard_allow is True


def test_named_server_rules_are_not_cross_server_wildcards(home):
    claude(allow=["mcp__github__get_issue", "Bash(ls:*)", "mcp_other"])
    report = scan()
    assert not perm_rules(report)
    assert client(report, "claude-code").cross_server_wildcard_allow is False
    assert client(report, "claude-code").authority_level.value == "scoped"


# PERM-003: auto-approval combined with unrestricted MCP access.


def test_claude_bypass_with_server_wide_allow_is_excessive(home):
    claude(allow=["mcp__github"], mode="bypassPermissions")
    report = scan()
    assert perm_rules(report) == ["PERM-001", "PERM-003"]
    assert Rule.BYPASSED_APPROVAL in {finding.rule_id for finding in report.findings}
    summary = client(report, "claude-code")
    assert summary.approval_mode.value == "auto_approve"
    assert summary.approval_mode_confidence.value == "declared"
    assert summary.authority_level.value == "excessive"
    finding = next(f for f in report.findings if f.rule_id == Rule.EXCESSIVE_AUTHORITY)
    assert (finding.severity.value, finding.source, finding.server_index) == ("high", "settings.json", None)


def test_codex_never_approval_with_unlisted_server_is_excessive(home):
    write("codex", 'approval_policy = "never"\n[mcp_servers.docs]\ncommand = "docs"\n')
    report = scan()
    assert perm_rules(report) == ["PERM-003"]
    authority, = server_authority(report, "codex")
    assert authority.tool_scope.value == "no_allowlist" and authority.runs_without_approval is True
    assert "declare_tool_restriction" in [item.value for item in authority.recommendations]


@pytest.mark.parametrize(
    "config, level",
    [
        # Listed tools only: auto-approval applies to a bounded, non-risky list.
        ('approval_policy = "never"\n[mcp_servers.d]\ncommand = "d"\nenabled_tools = ["search"]\n', "scoped"),
        # Prompting client: no allowlist is reported, not escalated.
        ('approval_policy = "on-request"\n[mcp_servers.d]\ncommand = "d"\n', "not_restricted"),
        # Disabled servers are not effective authority.
        ('approval_policy = "never"\n[mcp_servers.d]\ncommand = "d"\nenabled = false\n', "no_effective_servers"),
    ],
)
def test_codex_negative_cases_for_excessive_authority(home, config, level):
    write("codex", config)
    report = scan()
    assert not perm_rules(report)
    assert client(report, "codex").authority_level.value == level


def test_unknown_permissions_are_never_counted_as_permissive_or_safe(home):
    # Bypass mode with no matching MCP rule: other settings scopes may deny, so unknown.
    claude(mode="bypassPermissions")
    write("cursor", {"mcpServers": {"c": {"command": "x"}, "bad": 3}})
    report = scan()
    assert not perm_rules(report)
    for framework in ("claude-code", "cursor"):
        summary = client(report, framework)
        assert summary.authority_level.value == "unknown"
        assert summary.servers_all_tools == summary.servers_no_allowlist == 0
    authority, = server_authority(report, "claude-code")
    assert authority.assessment.value == "unknown"
    assert {item.value for item in authority.unknowns} >= {
        "tools_offered_not_assessed", "permissions_not_assessed", "other_settings_scopes_not_read",
    }
    assert authority.runs_without_approval is None and authority.high_risk_categories == []
    valid, invalid = server_authority(report, "cursor")
    assert valid.grant.value == "not_assessed"
    assert "invalid_entry" in [item.value for item in invalid.unknowns]
    assert client(report, "cursor").approval_mode.value == "not_assessed"


@pytest.mark.parametrize("mode", [["bypassPermissions"], {"x": 1}, "futureMode"])
def test_unrecognised_approval_mode_is_not_assessed(home, mode):
    claude(allow=["mcp__github"], mode=mode)
    report = scan()
    assert report.status == ScanStatus.COMPLETE
    summary = client(report, "claude-code")
    assert summary.approval_mode.value == "not_assessed"
    assert "approval_mode_not_assessed" in [item.value for item in summary.unknowns]
    assert perm_rules(report) == ["PERM-001"]


# PERM-004: high-risk categories without approval (name heuristic).


def test_high_risk_pre_approved_tools_are_perm_004_with_heuristic_label(home):
    claude(
        allow=[
            "mcp__github__get_issue",
            "mcp__github__runCommand",
            "mcp__github__write_file",
            "mcp__github__fetch_url",
            "mcp__github__delete_file",
        ],
        ask=["mcp__github__delete_file"],
    )
    report = scan()
    assert perm_rules(report) == ["PERM-004"]
    authority, = server_authority(report, "claude-code")
    assert [item.value for item in authority.high_risk_categories] == [
        "command_execution", "filesystem_write", "network_access",
    ]
    assert authority.category_confidence.value == "name_heuristic"
    assert authority.unclassified_allowed_count == 1
    assert "name heuristic" in next(
        f.title for f in report.findings if f.rule_id == Rule.HIGH_RISK_TOOLS_UNAPPROVED
    )


def test_read_only_names_and_asked_tools_are_not_perm_004(home):
    claude(
        allow=["mcp__github__get_issue", "mcp__github__list_directory", "mcp__github__create_pull_request"],
        ask=["mcp__github__run_command"],
    )
    assert not perm_rules(scan())


@pytest.mark.parametrize("policy, expected", [("never", ["PERM-004"]), ("on-request", [])])
def test_exposed_high_risk_tools_need_auto_approval_to_be_flagged(home, policy, expected):
    write(
        "codex",
        f'approval_policy = "{policy}"\n[mcp_servers.s]\ncommand = "s"\n'
        'enabled_tools = ["execute_command", "read_file"]\n',
    )
    assert perm_rules(scan()) == expected


@pytest.mark.parametrize(
    "name, expected",
    [
        ("run_command", {"command_execution"}),
        ("Run-PowerShell", {"command_execution"}),
        ("pwsh", {"command_execution"}),
        ("cmd", {"command_execution"}),
        ("shellExec", {"command_execution"}),
        ("execute", {"command_execution"}),
        ("write_file", {"filesystem_write"}),
        ("createDirectory", {"filesystem_write"}),
        ("chmod", {"filesystem_write"}),
        ("fetch", {"network_access"}),
        ("http_request", {"network_access"}),
        ("download_file", {"network_access"}),
        ("read_file", set()),
        ("list_directory", set()),
        ("create_pull_request", set()),
        ("fetch_issue", set()),
        ("execute_sql", set()),
        ("evaluate_model", set()),
        ("*", set()),
        ("redacted", set()),
    ],
)
def test_category_heuristic_is_conservative(name, expected):
    assert {category.value for category in risk_categories(name)} == expected


# Precedence, redaction, Windows and text output.


def test_overridden_reference_is_not_counted_twice(home):
    project = home / "project"
    project.mkdir()
    claude(allow=["mcp__shared"], servers=("shared",))
    write("claude-code", {"mcpServers": {"shared": {"command": "uvx", "args": ["t"]}}}, "project", project)
    report = scan(project)
    findings = [f for f in report.findings if f.rule_id == Rule.ALL_TOOLS_PRE_APPROVED]
    assert [(f.scope, f.server_index) for f in findings] == [("project", 1)]
    user, project_entry = server_authority(report, "claude-code")
    assert user.assessment.value == "not_effective"
    assert "documented_override" in [item.value for item in user.controls]
    assert client(report, "claude-code").servers_effective == 1


def test_authority_output_redacts_names_values_and_paths(home, capsys):
    claude(
        allow=[f"mcp__{CANARY}", f"mcp__{CANARY}__write_file", f"mcp__{CANARY}__{TOKEN}"],
        mode="bypassPermissions",
        servers=(CANARY,),
    )
    write(
        "codex",
        'approval_policy = "never"\n'
        f'[mcp_servers.{CANARY}]\ncommand = "{(home / CANARY).as_posix()}"\n'
        f'env = {{ API_KEY = "{TOKEN}" }}\n',
    )
    report = scan()
    payload = report.to_dict()
    authority = json.dumps(payload["tool_authority"])
    findings = json.dumps(payload["findings"])
    cli._render(report, "text")
    text = capsys.readouterr().out
    section = text[text.index("Tool authority"):]
    for output in (authority, findings, section):
        for private in (CANARY, TOKEN, str(home), "API_KEY", "write_file"):
            assert private not in output
    assert payload["tool_authority"]["basis"] == "declared_configuration_only"
    assert "claude-code: authority excessive; approval mode auto approve" in section
    assert f"user / {SIBLING} / MCP entry 1: pre approved all tools; filesystem write; rules PERM-001, PERM-004" in section
    assert "codex: authority excessive" in section


def test_windows_platform_scan_reports_authority(home, monkeypatch):
    import shutil

    # Python 3.12+ shutil.which reads Windows-only APIs when sys.platform is win32.
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "platform", "win32")
    write(
        "codex",
        'approval_policy = "never"\n[mcp_servers.w]\n'
        'command = "C:\\\\Program Files\\\\nodejs\\\\npx.cmd"\n'
        'enabled_tools = ["Invoke-PowerShell", "Write-File"]\n',
    )
    report = scan()
    assert report.status == ScanStatus.COMPLETE
    assert perm_rules(report) == ["PERM-004"]
    authority, = server_authority(report, "codex")
    assert [item.value for item in authority.high_risk_categories] == [
        "command_execution", "filesystem_write",
    ]


def test_no_configuration_has_no_authority_section(home, capsys):
    report = scan()
    assert report.tool_authority.clients == [] and report.to_dict()["tool_authority"]["servers"] == []
    cli._render(report, "text")
    assert "Tool authority" not in capsys.readouterr().out


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_authority_through_real_entrypoint_is_passive_and_redacted(tmp_path, output_format):
    # Audit hook forbids processes, sockets and writes; configured commands would trip it.
    from test_local_scan_entrypoint import run_scan

    codex = tmp_path / "home" / ".codex"
    codex.mkdir(parents=True)
    (codex / "config.toml").write_text(
        'approval_policy = "never"\n'
        f'[mcp_servers.{CANARY}]\ncommand = "{Path(sys.executable).as_posix()}"\n'
        f'args = ["-c", "{CANARY}"]\nenabled_tools = ["run_command", "get_status"]\n',
        encoding="utf-8",
    )
    result = run_scan(tmp_path, ["scan", "--format", output_format])
    assert result.returncode == 0, result.stderr
    if output_format == "json":
        payload = json.loads(result.stdout)
        assert payload["status"] == "complete"
        rules = sorted(f["rule_id"] for f in payload["findings"])
        # MCP-005 (#2693) also fires: the fixture launches through `python -c`.
        assert rules == ["MCP-005", "PERM-004"]
        summary, = payload["tool_authority"]["clients"]
        assert summary["authority_level"] == "broad"
        server, = payload["tool_authority"]["servers"]
        assert server["runs_without_approval"] is True
        assert server["category_confidence"] == "name_heuristic"
        assert "tools_offered_not_assessed" in server["unknowns"]
    else:
        assert "codex: authority broad; approval mode auto approve" in result.stdout
        assert "command execution; rules PERM-004" in result.stdout


def test_descriptions_and_hostile_tool_names_do_not_drive_classification(home):
    # Descriptions are never read; unsafe names are redacted and stay unclassified.
    write(
        "codex",
        'approval_policy = "never"\n[mcp_servers.s]\ncommand = "s"\n'
        'description = "run_command shell exec write_file"\n'
        'enabled_tools = ["run command; sh", "get\\nshell", "\\u001b[31mexec"]\n',
    )
    report = scan()
    assert not perm_rules(report)
    authority, = server_authority(report, "codex")
    assert authority.high_risk_categories == [] and authority.category_confidence is None
    assert authority.unclassified_allowed_count is None and authority.allowed_count == 3
