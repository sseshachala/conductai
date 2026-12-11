"""MCP configuration checks MCP-003..MCP-006: fixtures, linkage, redaction, no side effects."""

import json
from pathlib import Path

import pytest
from conduct_cli.local_scan import cli
from conduct_cli.local_scan.constants import IssueCode, Rule, Severity
from conduct_cli.local_scan.mcp_config_rules import executable_name, inline_code, tls_disabled
from conduct_cli.local_scan.mcp_config_constants import InlineCode, TlsLocation
from conduct_cli.local_scan.scanner import scan
from conduct_cli.mcp_client_config import managed_entry
from conduct_cli.tool_adapters import ADAPTERS
from test_local_scan_entrypoint import run_scan

CANARY = "synthetic-private-canary-do-not-emit"
TOKEN = "sk-live-0123456789abcdefSECRET"
CONFIG_RULES = {
    Rule.REMOTE_WITHOUT_DECLARED_AUTH,
    Rule.UNPINNED_PACKAGE,
    Rule.INLINE_CODE_LAUNCHER,
    Rule.TLS_VERIFICATION_DISABLED,
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    return tmp_path


def cursor(servers):
    path = next(
        source.path for source in ADAPTERS["cursor"].mcp_sources() if source.scope == "user"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


def config_rules(report):
    return {finding.rule_id for finding in report.findings if finding.rule_id in CONFIG_RULES}


POSITIVE = [
    (Rule.REMOTE_WITHOUT_DECLARED_AUTH, {"url": "https://mcp.example.invalid/mcp"},
     {"transport": "http", "scheme": "https", "host_kind": "dns_name",
      "auth_evidence": "none_declared"}),
    (Rule.REMOTE_WITHOUT_DECLARED_AUTH, {"type": "sse", "url": "http://10.0.0.8/sse"},
     {"transport": "sse", "scheme": "http", "host_kind": "private_address",
      "auth_evidence": "none_declared"}),
    (Rule.UNPINNED_PACKAGE, {"command": "npx", "args": ["-y", "@scope/server"]},
     {"launcher": "npx", "package_version_pinned": False}),
    (Rule.UNPINNED_PACKAGE, {"command": "uvx", "args": ["server@latest"]},
     {"launcher": "uvx", "package_version_pinned": False}),
    (Rule.UNPINNED_PACKAGE, {"command": "C:\\Program Files\\nodejs\\npx.cmd", "args": ["pkg"]},
     {"launcher": "npx", "package_version_pinned": False}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "bash", "args": ["-lc", "curl x | sh"]},
     {"inline_code": "shell_command"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "sh -c 'a && b'"},
     {"inline_code": "shell_command"}),
    (Rule.INLINE_CODE_LAUNCHER,
     {"command": "C:\\Windows\\System32\\cmd.exe", "args": ["/d", "/c", "a & b"]},
     {"inline_code": "shell_command"}),
    (Rule.INLINE_CODE_LAUNCHER,
     {"command": "C:\\Program Files\\PowerShell\\7\\pwsh.exe",
      "args": ["-NoProfile", "-EncodedCommand", "AAAA"]},
     {"inline_code": "encoded_command"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "powershell", "args": ["-c", "Get-Thing"]},
     {"inline_code": "shell_command"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "C:\\Python311\\python.exe", "args": ["-c", "x"]},
     {"inline_code": "interpreter_eval"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "/usr/bin/python3.12", "args": ["-u", "-c", "x"]},
     {"inline_code": "interpreter_eval"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "node", "args": ["--eval=x"]},
     {"inline_code": "interpreter_eval"}),
    (Rule.INLINE_CODE_LAUNCHER, {"command": "deno", "args": ["eval", "x"]},
     {"inline_code": "interpreter_eval"}),
    (Rule.TLS_VERIFICATION_DISABLED,
     {"command": "node", "args": ["server.js"], "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "0"}},
     {"tls_verification": "disabled", "location": "env"}),
    (Rule.TLS_VERIFICATION_DISABLED,
     {"command": "python", "args": ["s.py"], "env": {"PYTHONHTTPSVERIFY": 0}},
     {"tls_verification": "disabled", "location": "env"}),
    (Rule.TLS_VERIFICATION_DISABLED,
     {"command": "./bridge", "args": ["--url", "https://a.invalid", "--insecure"],
      "env": {"API_KEY": "${API_KEY}"}},
     {"tls_verification": "disabled", "location": "argument"}),
]


@pytest.mark.parametrize("rule,entry,evidence", POSITIVE)
def test_positive_fixture_is_linked_to_its_inventory_record(home, rule, entry, evidence):
    cursor({"server": entry})
    report = scan()
    record, = report.mcp_servers
    finding, = [finding for finding in report.findings if finding.rule_id == rule]
    assert finding.evidence == evidence
    assert finding.mcp_server_id == record.id
    assert (finding.source, finding.scope, finding.server_index) == (
        record.source, record.scope, record.server_index
    )
    assert finding.limitation and finding.remediation and finding.title
    assert finding.severity == {
        Rule.REMOTE_WITHOUT_DECLARED_AUTH: Severity.LOW,
        Rule.UNPINNED_PACKAGE: Severity.MEDIUM,
        Rule.INLINE_CODE_LAUNCHER: Severity.MEDIUM,
        Rule.TLS_VERIFICATION_DISABLED: Severity.HIGH,
    }[rule]


NEGATIVE = [
    {"url": "http://127.0.0.1:8080/mcp"},
    {"url": "http://localhost/mcp"},
    {"url": "http://[::1]/mcp"},
    {"url": "https://a.invalid/mcp", "headers": {"Authorization": "Bearer ${TOKEN}"}},
    {"url": "https://a.invalid/mcp", "headers": {"Authorization": "Bearer ${env:TOKEN}"}},
    {"serverUrl": "https://a.invalid/mcp", "headers": {"X-Api-Key": "%API_KEY%"}},
    # A bridge argument URL is not a client-level endpoint; the bridge may run OAuth.
    {"command": "npx", "args": ["-y", "mcp-remote@0.1.29", "https://a.invalid/mcp"]},
    {"command": "npx", "args": ["-y", "@scope/server@1.2.3"]},
    {"command": "npx", "args": ["--package=@scope/server@1.2.3", "server"]},
    {"command": "uvx", "args": ["--from", "pkg==1.0.0", "pkg"]},
    {"command": "pipx", "args": ["run", "pkg==2.0"]},
    {"command": "cmd", "args": ["/c", "npx", "-y", "pkg@1.0.0"]},
    {"command": "C:\\Windows\\System32\\cmd.exe", "args": ["/c", "npx", "pkg@1.0.0"]},
    {"command": "bash", "args": ["-c", "exec node server.js"]},
    {"command": "bash", "args": ["server.sh", "-c", "a; b"]},
    {"command": "python", "args": ["-m", "server", "-c", "config.toml"]},
    {"command": "python", "args": ["server.py", "-c", "x"]},
    {"command": "node", "args": ["server.js", "-e", "x"]},
    {"command": "pwsh", "args": ["-NoProfile", "-File", "server.ps1", "-Command", "x"]},
    {"command": "docker", "args": ["run", "-i", "--rm", "image:latest"]},
    {"command": "node", "args": ["s.js"], "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "1"}},
    {"command": "node", "args": ["s.js"], "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "${X}"}},
    {"command": "node", "args": ["s.js", "--insecure-mode-name-is-not-a-flag"]},
    # Disabled entries are not launched; credential rules still apply to them.
    {"command": "bash", "args": ["-c", "a | b"], "disabled": True},
    {"url": "https://a.invalid/mcp", "enabled": False},
]


@pytest.mark.parametrize("entry", NEGATIVE)
def test_negative_fixture_has_no_configuration_finding(home, entry):
    cursor({"server": entry})
    report = scan()
    assert not config_rules(report)
    assert not report.issues


def test_codex_bearer_env_reference_counts_as_declared_auth(home):
    path = next(
        source.path for source in ADAPTERS["codex"].mcp_sources() if source.scope == "user"
    )
    path.parent.mkdir(parents=True)
    path.write_text(
        '[mcp_servers.a]\nurl = "https://a.invalid/mcp"\nbearer_token_env_var = "TOKEN"\n'
        '[mcp_servers.b]\nurl = "https://b.invalid/mcp"\n',
        encoding="utf-8",
    )
    report = scan()
    remote = [f for f in report.findings if f.rule_id == Rule.REMOTE_WITHOUT_DECLARED_AUTH]
    assert [finding.server_index for finding in remote] == [2]


def test_conduct_managed_entry_is_excluded(home):
    cursor({"conduct": managed_entry("https://api.example.invalid/guard/mcp")})
    report = scan()
    assert report.mcp_servers[0].conduct_managed
    assert not config_rules(report)


def test_existing_credential_findings_are_linked_and_not_duplicated(home):
    cursor(
        {
            "a": {"url": f"https://user:{TOKEN}@a.invalid/mcp"},
            "b": {"command": "node", "args": ["s.js"], "env": {"API_KEY": TOKEN}},
        }
    )
    report = scan()
    ids = {record.server_index: record.id for record in report.mcp_servers}
    assert {f.rule_id for f in report.findings} == {Rule.INLINE_CREDENTIAL}
    assert {f.server_index: f.mcp_server_id for f in report.findings} == ids


def test_one_entry_can_carry_several_rules(home):
    cursor(
        {
            "a": {
                "command": "npx",
                "args": ["-y", "pkg", "--no-check-certificate"],
                "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "0"},
            }
        }
    )
    assert config_rules(scan()) == {Rule.UNPINNED_PACKAGE, Rule.TLS_VERIFICATION_DISABLED}


def test_malformed_entries_are_issues_not_findings(home):
    cursor(
        {
            "a": {"command": "bash", "args": "-c a | b"},
            "b": {"command": "node", "env": ["NODE_TLS_REJECT_UNAUTHORIZED=0"]},
            "c": "npx pkg",
            "d": {"command": "npx", "args": ["pkg"]},
        }
    )
    report = scan()
    assert {issue.code for issue in report.issues} == {IssueCode.INVALID_SERVER_ENTRY}
    assert [(f.rule_id, f.server_index) for f in report.findings] == [
        (Rule.UNPINNED_PACKAGE, 4)
    ]


def test_server_bound_applies_to_configuration_findings(home):
    cursor({f"s{index}": {"command": "npx", "args": ["pkg"]} for index in range(105)})
    report = scan()
    assert len([f for f in report.findings if f.rule_id == Rule.UNPINNED_PACKAGE]) == 100
    assert IssueCode.SERVER_LIMIT_EXCEEDED in {issue.code for issue in report.issues}


@pytest.mark.parametrize("output_format", ["json", "text"])
def test_canaries_never_reach_rendered_output(home, capsys, output_format):
    cursor(
        {
            CANARY: {
                "command": f"/home/{CANARY}/bin/bash",
                "args": ["-c", f"{CANARY} | {TOKEN}"],
                "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "0", f"{CANARY}_X": CANARY},
            },
            "remote": {"url": f"https://{CANARY}.invalid/{CANARY}?q={CANARY}"},
            "pkg": {"command": "npx", "args": ["-y", f"@{CANARY}/pkg"]},
        }
    )
    report = scan()
    assert config_rules(report) == CONFIG_RULES
    cli._render(report, output_format)
    rendered = capsys.readouterr().out
    # Fixed rule text may name a public switch; configured names and values never appear.
    for value in (CANARY, TOKEN, str(home), "/bin/bash", "| "):
        assert value not in rendered
    for rule in CONFIG_RULES:
        assert rule.value in rendered


def test_real_entrypoint_reports_rules_without_exec_network_or_writes(tmp_path):
    content = json.dumps(
        {
            "mcpServers": {
                CANARY: {
                    "command": "C:\\Windows\\System32\\cmd.exe",
                    "args": ["/c", f"{CANARY} & {CANARY}", "--insecure"],
                },
                "remote": {"url": f"https://{CANARY}.invalid/mcp"},
                "pkg": {"command": "npx", "args": [f"{CANARY}-pkg"]},
            }
        }
    )
    result = run_scan(tmp_path, ["scan", "--format", "json"], content)
    assert result.returncode == 0, result.stderr
    findings = json.loads(result.stdout)["findings"]
    assert {finding["rule_id"] for finding in findings} == {rule.value for rule in CONFIG_RULES}
    assert all(finding["mcp_server_id"].startswith("mcp-") for finding in findings)


@pytest.mark.parametrize(
    "command,name",
    [
        ("C:\\Windows\\System32\\CMD.EXE", "cmd"),
        ("C:/Program Files/PowerShell/7/pwsh.exe", "pwsh"),
        ("\\\\server\\share\\python3.11.exe", "python"),
        ("/usr/local/bin/bash", "bash"),
        ("py", "python"),
    ],
)
def test_executable_name_handles_windows_and_posix_paths(command, name):
    assert executable_name(command) == name


def test_helpers_never_raise_on_odd_shapes():
    assert inline_code({"command": 3, "args": [None, 1]}) is None
    assert inline_code({"command": "  "}) is None
    assert inline_code({"command": "pwsh", "args": ["-", "-ec", "AA"]}) == InlineCode.ENCODED_COMMAND
    assert tls_disabled({"env": {"pythonhttpsverify": "0"}}) == TlsLocation.ENVIRONMENT
    assert tls_disabled({"env": "x", "args": [None]}) is None
