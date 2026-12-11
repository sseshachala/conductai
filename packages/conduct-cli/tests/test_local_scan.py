"""Passive configuration findings, scope, redaction and explicit coverage."""

import json
from pathlib import Path

import pytest
from conduct_cli.local_scan.constants import (
    MAX_SERVERS_PER_SOURCE,
    IssueCode,
    Rule,
    ScanStatus,
)
from conduct_cli.local_scan.scanner import scan
from conduct_cli.tool_adapters import ADAPTERS

CANARY = "synthetic-private-canary-do-not-emit"


@pytest.fixture
def local_home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    return tmp_path


def write_json(tool, document, scope="user"):
    source = next(
        source for source in ADAPTERS[tool].mcp_sources() if source.scope == scope
    )
    source.path.parent.mkdir(parents=True, exist_ok=True)
    source.path.write_text(json.dumps(document), encoding="utf-8")
    return source.path


def test_empty_home_is_anonymous_and_read_only(local_home):
    report = scan()
    assert report.status == ScanStatus.COMPLETE
    assert not report.subjects
    assert report.account_linked is False
    assert report.installation_id is None
    assert not list(local_home.iterdir())
    assert report.scan_id != scan().scan_id


def test_mcp_findings_exclude_names_values_endpoints_and_paths(local_home):
    write_json(
        "cursor",
        {
            "mcpServers": {
                CANARY: {
                    "url": f"http://{CANARY}.invalid/mcp?token={CANARY}",
                    "headers": {"Authorization": f"Bearer {CANARY}"},
                }
            }
        },
    )
    report = scan()
    assert report.status == ScanStatus.COMPLETE
    assert {finding.rule_id for finding in report.findings} == {
        Rule.INLINE_CREDENTIAL,
        Rule.INSECURE_TRANSPORT,
    }
    assert all(finding.server_index == 1 for finding in report.findings)
    assert report.subjects[0].framework == "cursor"
    assert report.subjects[0].protection_status == "unverified"
    rendered = json.dumps(report.to_dict())
    assert CANARY not in rendered
    assert str(local_home) not in rendered
    assert "Authorization" not in rendered


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1/mcp",
        "http://[::1]/mcp",
        "http://localhost:8123/mcp",
        "https://example.invalid/mcp",
    ],
)
def test_loopback_and_tls_are_not_remote_plaintext_findings(local_home, endpoint):
    write_json("cursor", {"mcpServers": {"example": {"url": endpoint}}})
    # A remote HTTPS endpoint with no declared authentication is MCP-003, not MCP-002.
    assert Rule.INSECURE_TRANSPORT not in {finding.rule_id for finding in scan().findings}


@pytest.mark.parametrize(
    "reference", ["${TOKEN}", "${env:TOKEN}", "$TOKEN", "%TOKEN%", "Bearer ${TOKEN}"]
)
def test_supported_secret_references_are_not_literal_credentials(local_home, reference):
    write_json(
        "cursor",
        {
            "mcpServers": {
                "example": {
                    "url": "https://example.invalid/mcp",
                    "headers": {"Authorization": reference},
                }
            }
        },
    )
    assert not scan().findings


def test_stdio_credentials_are_detected_without_execution(local_home, monkeypatch):
    import subprocess

    def forbidden(*args, **kwargs):
        pytest.fail("A configured command was executed")

    monkeypatch.setattr(subprocess, "run", forbidden)
    write_json(
        "cursor",
        {
            "mcpServers": {
                CANARY: {
                    "command": CANARY,
                    "args": ["--header", f"Authorization: Bearer {CANARY}"],
                }
            }
        },
    )
    report = scan()
    assert {finding.rule_id for finding in report.findings} == {Rule.INLINE_CREDENTIAL}
    assert CANARY not in json.dumps(report.to_dict())


@pytest.mark.parametrize(
    "key",
    ["API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "CLIENT_SECRET"],
)
def test_credential_environment_values_are_detected(local_home, key):
    write_json(
        "cursor",
        {"mcpServers": {"example": {"command": "not-executed", "env": {key: CANARY}}}},
    )
    report = scan()
    assert {finding.rule_id for finding in report.findings} == {Rule.INLINE_CREDENTIAL}
    assert CANARY not in json.dumps(report.to_dict())


def test_codex_bearer_environment_name_is_not_an_inline_token(local_home):
    path = ADAPTERS["codex"].root() / "config.toml"
    path.parent.mkdir()
    path.write_text(
        '[mcp_servers.example]\nurl = "https://example.invalid/mcp"\nbearer_token_env_var = "MY_TOKEN"\n'
    )
    assert not scan().findings


def test_oversized_configuration_is_not_read_as_clean(local_home):
    from conduct_cli.config_constants import MAX_CONFIG_BYTES

    path = write_json("cursor", {})
    with path.open("wb") as stream:
        stream.truncate(MAX_CONFIG_BYTES + 1)
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    assert IssueCode.CONFIG_UNREADABLE in {issue.code for issue in report.issues}


def test_user_config_symlink_outside_root_is_not_read(local_home, monkeypatch):
    from conduct_cli.local_scan import scanner

    path = write_json("cursor", {})
    path.unlink()
    outside = local_home / "outside.json"
    outside.write_text(json.dumps({"mcpServers": {CANARY: {"command": CANARY}}}))
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    original = scanner.read_document

    def checked(candidate):
        assert candidate != path
        return original(candidate)

    monkeypatch.setattr(scanner, "read_document", checked)
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    assert IssueCode.PATH_OUTSIDE_SCOPE in {issue.code for issue in report.issues}


def test_claude_and_codex_checks_reuse_catalog_locations(local_home):
    write_json(
        "claude-code",
        {"permissions": {"defaultMode": "bypassPermissions"}},
        scope="legacy-user",
    )
    codex = ADAPTERS["codex"].root() / "config.toml"
    codex.parent.mkdir()
    codex.write_text(
        'sandbox_mode = "danger-full-access"\napproval_policy = "never"\n',
        encoding="utf-8",
    )
    assert {finding.rule_id for finding in scan().findings} == {
        Rule.UNRESTRICTED_CODEX,
        Rule.BYPASSED_APPROVAL,
    }


@pytest.mark.parametrize(
    "content",
    [
        "{malformed",
        "[]",
        '{"mcpServers": []}',
        '{"mcpServers": {"bad": null}}',
        '{"mcpServers": {"bad": {"headers": []}}}',
    ],
)
def test_invalid_configuration_has_incomplete_coverage(local_home, content):
    path = write_json("cursor", {})
    path.write_text(content, encoding="utf-8")
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    assert report.issues
    assert report.subjects[0].protection_status == "unverified"


def test_large_map_is_bounded_and_marked_partial(local_home):
    write_json(
        "cursor",
        {
            "mcpServers": {
                str(i): {"command": "not-executed"}
                for i in range(MAX_SERVERS_PER_SOURCE + 1)
            }
        },
    )
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    assert report.subjects[0].mcp_server_count == MAX_SERVERS_PER_SOURCE
    assert IssueCode.SERVER_LIMIT_EXCEEDED in {issue.code for issue in report.issues}


def test_project_is_explicit_and_does_not_implicitly_scan_cwd(local_home, monkeypatch):
    project = local_home / CANARY
    (project / ".cursor").mkdir(parents=True)
    (project / ".cursor/mcp.json").write_text(
        json.dumps({"mcpServers": {"example": {"url": "http://remote.invalid"}}})
    )
    monkeypatch.chdir(project)
    assert not scan().findings
    report = scan(project)
    assert {finding.rule_id for finding in report.findings} == {
        Rule.INSECURE_TRANSPORT,
        Rule.REMOTE_WITHOUT_DECLARED_AUTH,
    }
    assert {finding.scope for finding in report.findings} == {"project"}
    assert CANARY not in json.dumps(report.to_dict())


def test_symlink_escape_is_partial_and_preserves_user_findings(local_home):
    write_json("cursor", {"mcpServers": {"example": {"url": "http://remote.invalid"}}})
    project = local_home / "project"
    (project / ".cursor").mkdir(parents=True)
    outside = local_home / "outside.json"
    outside.write_text("{}")
    try:
        (project / ".cursor/mcp.json").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    report = scan(project)
    assert report.status == ScanStatus.PARTIAL
    assert Rule.INSECURE_TRANSPORT in {finding.rule_id for finding in report.findings}
    assert IssueCode.PATH_OUTSIDE_SCOPE in {issue.code for issue in report.issues}


def test_missing_project_cannot_be_reported_clean(local_home):
    report = scan(local_home / CANARY)
    assert report.status == ScanStatus.PARTIAL
    assert IssueCode.PROJECT_UNAVAILABLE in {issue.code for issue in report.issues}
    assert CANARY not in json.dumps(report.to_dict())


def test_configured_root_override_keeps_paths_private(local_home, monkeypatch):
    custom = local_home / CANARY
    custom.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(custom))
    (custom / "config.toml").write_text(
        'sandbox_mode = "danger-full-access"\napproval_policy = "never"\n'
    )
    report = scan()
    assert report.subjects[0].framework == "codex"
    assert CANARY not in json.dumps(report.to_dict())


def test_unreadable_source_does_not_discard_other_tools(local_home, monkeypatch):
    from conduct_cli.local_scan import scanner

    write_json("cursor", {})
    write_json(
        "claude-code",
        {"permissions": {"defaultMode": "bypassPermissions"}},
        scope="legacy-user",
    )
    original = scanner.read_document

    def read(path):
        if path.name == "mcp.json":
            raise PermissionError(CANARY)
        return original(path)

    monkeypatch.setattr(scanner, "read_document", read)
    report = scan()
    assert report.status == ScanStatus.PARTIAL
    assert Rule.BYPASSED_APPROVAL in {finding.rule_id for finding in report.findings}
    assert CANARY not in json.dumps(report.to_dict())


def test_inaccessible_sibling_keeps_its_own_subject_identity(local_home, monkeypatch):
    sibling = write_json("claude-code", {})
    write_json("cursor", {})
    original = Path.lstat

    def lstat(path, *args, **kwargs):
        if path == sibling:
            raise PermissionError(CANARY)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    report = scan()
    subjects = {subject.id: subject.framework for subject in report.subjects}
    assert report.status == ScanStatus.PARTIAL
    assert subjects[report.issues[0].subject_id] == "claude-code"
    assert set(subjects.values()) == {"claude-code", "cursor"}
