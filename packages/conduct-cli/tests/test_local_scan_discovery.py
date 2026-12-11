"""Configuration evidence stays distinct from installation and runtime claims."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from conduct_cli.local_scan import discovery, scanner
from conduct_cli.local_scan.constants import (
    NOT_ASSESSED,
    HomeLocation,
    InstallationStatus,
    SOURCE_SIBLING_LABEL,
    ConfigurationStatus,
    IssueCode,
    Rule,
    ScanStatus,
    SourceStatus,
)
from conduct_cli.tool_adapters import ADAPTERS

CANARY = "synthetic-discovery-private-value"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    # Installation probes are deterministic unless a test opts into evidence.
    monkeypatch.setattr(discovery.shutil, "which", lambda _: None)
    monkeypatch.setattr(discovery, "application_dirs", lambda: ())
    return tmp_path


def write_source(tool, document, project=None, scope="user"):
    source = next(
        source for source in ADAPTERS[tool].mcp_sources(project)
        if source.scope == scope
    )
    source.path.parent.mkdir(parents=True, exist_ok=True)
    source.path.write_text(document, encoding="utf-8")
    return source.path


def assert_private(report, home):
    encoded = json.dumps(report.to_dict())
    assert CANARY not in encoded
    assert str(home) not in encoded
    assert report.account_linked is False
    assert report.installation_id is None
    assert all(subject.runtime_status == NOT_ASSESSED for subject in report.subjects)
    assert all(subject.version_status == NOT_ASSESSED for subject in report.subjects)
    assert all(
        subject.effective_configuration_status == NOT_ASSESSED
        for subject in report.subjects
    )


def test_root_only_does_not_claim_configuration_installation_or_runtime(local):
    ADAPTERS["cursor"].root().mkdir()
    report = scanner.scan()
    subject, = report.subjects
    assert subject.framework == "cursor"
    assert subject.configuration_status == ConfigurationStatus.ROOT_ONLY
    assert subject.configuration_count == 0
    assert subject.configuration_sources[0].status == SourceStatus.MISSING
    assert report.status == ScanStatus.COMPLETE
    assert_private(report, local)


def test_codex_shared_custom_home_is_one_subject_not_two_installed_clients(local, monkeypatch):
    custom = local / CANARY
    monkeypatch.setenv("CODEX_HOME", str(custom))
    write_source("codex", '[mcp_servers.local]\ncommand = "do-not-run"\n')
    report = scanner.scan()
    subject, = report.subjects
    assert [surface.surface for surface in subject.surfaces] == ["codex-cli", "codex-desktop"]
    assert [surface.installation_status for surface in subject.surfaces] == [
        InstallationStatus.NOT_FOUND, InstallationStatus.NOT_ASSESSED,
    ]
    assert subject.home_location == HomeLocation.ENVIRONMENT
    assert subject.home_variable == "CODEX_HOME"
    assert subject.configuration_status == ConfigurationStatus.DETECTED
    assert subject.configuration_sources[0].source == "config.toml"
    assert subject.configuration_sources[0].status == SourceStatus.PARSED
    assert len(report.subjects) == 1
    assert_private(report, local)


def test_user_and_project_duplicates_are_references_not_effective_precedence(local):
    project = local / CANARY
    project.mkdir()
    write_source("codex", '[mcp_servers.duplicate]\nurl = "http://first.invalid/mcp"\n')
    write_source(
        "codex", '[mcp_servers.duplicate]\nurl = "http://second.invalid/mcp"\n',
        project=project, scope="project",
    )
    report = scanner.scan(project)
    subject, = report.subjects
    assert subject.configuration_count == 2
    assert subject.mcp_server_count == 2
    assert [source.scope for source in subject.configuration_sources] == ["user", "project"]
    assert all(source.status == SourceStatus.PARSED for source in subject.configuration_sources)
    assert {finding.scope for finding in report.findings} == {"user", "project"}
    assert {finding.rule_id for finding in report.findings} == {
        Rule.INSECURE_TRANSPORT,
        Rule.REMOTE_WITHOUT_DECLARED_AUTH,
    }
    assert_private(report, local)


def test_claude_sources_keep_catalog_scope_and_hide_custom_home(local, monkeypatch):
    custom = local / CANARY
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(custom))
    project = local / "project"
    project.mkdir()
    for scope in ("legacy-user", "user", "project"):
        write_source("claude-code", "{}", project, scope)
    report = scanner.scan(project)
    subject, = report.subjects
    assert subject.configuration_count == 3
    assert [source.source for source in subject.configuration_sources] == [
        "settings.json", SOURCE_SIBLING_LABEL, ".mcp.json",
    ]
    assert [source.scope for source in subject.configuration_sources] == [
        "legacy-user", "user", "project",
    ]
    assert all(source.status == SourceStatus.PARSED for source in subject.configuration_sources)
    assert_private(report, local)


@pytest.mark.parametrize(
    ("content", "status"),
    [
        ('{"mcpServers": []}', SourceStatus.INVALID),
        ('{"mcpServers": {"bad": null}}', SourceStatus.PARTIAL),
        ("[]", SourceStatus.INVALID),
        ("{malformed", SourceStatus.INVALID),
    ],
)
def test_invalid_mcp_data_is_not_a_successfully_assessed_source(local, content, status):
    write_source("cursor", content)
    report = scanner.scan()
    subject, = report.subjects
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    assert subject.configuration_sources[0].status == status
    assert report.status == ScanStatus.PARTIAL
    assert_private(report, local)


def test_malformed_user_config_retains_independent_project_evidence(local):
    project = local / "project"
    project.mkdir()
    write_source("cursor", "{malformed")
    write_source("cursor", "{}", project, "project")
    report = scanner.scan(project)
    subject, = report.subjects
    assert subject.configuration_count == 1
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    assert [source.status for source in subject.configuration_sources] == [
        SourceStatus.INVALID, SourceStatus.PARSED,
    ]
    assert report.status == ScanStatus.PARTIAL
    assert_private(report, local)


def test_permission_denied_is_source_evidence_without_exception_data(local, monkeypatch):
    path = write_source("cursor", "{}")
    original = scanner.read_document

    def denied(candidate):
        if candidate == path:
            raise PermissionError(CANARY)
        return original(candidate)

    monkeypatch.setattr(scanner, "read_document", denied)
    report = scanner.scan()
    subject, = report.subjects
    assert subject.configuration_sources[0].status == SourceStatus.UNREADABLE
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    assert IssueCode.CONFIG_UNREADABLE in {issue.code for issue in report.issues}
    assert_private(report, local)


def test_unsupported_adapter_platform_never_parses_its_configuration(local, monkeypatch):
    write_source("cursor", "{}")
    monkeypatch.setitem(ADAPTERS, "cursor", replace(ADAPTERS["cursor"], platforms=()))
    monkeypatch.setattr(scanner, "read_document", lambda _: pytest.fail("Unsupported source parsed"))
    report = scanner.scan()
    subject, = report.subjects
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    assert subject.configuration_count == 0
    assert report.status == ScanStatus.PARTIAL
    assert report.issues[0].code == IssueCode.UNSUPPORTED_PLATFORM
    assert_private(report, local)


def test_rejected_project_source_has_its_catalog_label_and_preserves_user_source(local):
    project = local / "project"
    (project / ".cursor").mkdir(parents=True)
    outside = local / CANARY
    outside.write_text("{}", encoding="utf-8")
    try:
        (project / ".cursor/mcp.json").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks unavailable")
    write_source("cursor", "{}")
    report = scanner.scan(project)
    subject, = report.subjects
    assert subject.configuration_count == 1
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    evidence = {(source.source, source.scope): source.status for source in subject.configuration_sources}
    assert evidence[(".cursor/mcp.json", "project")] == SourceStatus.OUTSIDE_SCOPE
    assert evidence[("mcp.json", "user")] == SourceStatus.PARSED
    assert_private(report, local)


def test_non_utf8_configuration_is_invalid_not_clean(local):
    path = write_source("cursor", "{}")
    path.write_bytes(b'{"mcpServers": {"\xff": {}}}')
    report = scanner.scan()
    subject, = report.subjects
    assert subject.configuration_sources[0].status == SourceStatus.INVALID
    assert report.status == ScanStatus.PARTIAL


def test_codex_cli_and_desktop_installation_evidence_is_per_surface(local, monkeypatch):
    applications = local / "Applications"
    (applications / "Codex.app").mkdir(parents=True)
    monkeypatch.setattr(discovery, "application_dirs", lambda: (applications,))
    monkeypatch.setattr(discovery.shutil, "which", lambda name: None)
    write_source("codex", "")
    report = scanner.scan()
    subject, = report.subjects
    evidence = {surface.surface: surface for surface in subject.surfaces}
    assert evidence["codex-desktop"].installation_status == InstallationStatus.FOUND
    assert evidence["codex-cli"].installation_status == InstallationStatus.NOT_FOUND
    assert all(surface.runtime_status == NOT_ASSESSED for surface in subject.surfaces)
    assert subject.runtime_status == NOT_ASSESSED
    assert_private(report, local)


def test_executable_presence_is_not_configuration_or_running_evidence(local, monkeypatch):
    found = local / CANARY / "codex"
    monkeypatch.setattr(discovery.shutil, "which", lambda name: str(found) if name == "codex" else None)
    assert scanner.scan().subjects == []
    ADAPTERS["codex"].root().mkdir()
    report = scanner.scan()
    subject, = report.subjects
    evidence = {surface.surface: surface.installation_status for surface in subject.surfaces}
    assert evidence == {
        "codex-cli": InstallationStatus.FOUND,
        "codex-desktop": InstallationStatus.NOT_ASSESSED,
    }
    assert subject.configuration_status == ConfigurationStatus.ROOT_ONLY
    assert_private(report, local)


def test_probe_failure_is_unknown_not_absent(local, monkeypatch):
    def denied(_):
        raise PermissionError(CANARY)

    monkeypatch.setattr(discovery.shutil, "which", denied)
    write_source("claude-code", "{}")
    report = scanner.scan()
    subject, = report.subjects
    assert subject.surfaces[0].installation_status == InstallationStatus.NOT_ASSESSED
    assert_private(report, local)


def test_application_bundles_are_probed_only_on_macos(local, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(Path, "home", lambda: local)
    monkeypatch.setattr(discovery.sys, "platform", "linux")
    assert discovery.application_dirs() == ()
    monkeypatch.setattr(discovery.sys, "platform", "darwin")
    assert discovery.application_dirs()[1] == local / "Applications"


def test_blank_home_override_uses_default_home_not_current_directory(local, monkeypatch):
    monkeypatch.chdir(local)
    monkeypatch.setenv("CODEX_HOME", "  ")
    assert ADAPTERS["codex"].root() == local / ".codex"
    (local / "config.toml").write_text('[mcp_servers.x]\nurl = "http://cwd.invalid"\n')
    report = scanner.scan()
    assert report.subjects == []


def test_custom_home_wins_over_default_home(local, monkeypatch):
    write_source("claude-code", '{"mcpServers": {"default": {"url": "http://a.invalid"}}}')
    custom = local / CANARY
    custom.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(custom))
    write_source("claude-code", "{}", scope="legacy-user")
    report = scanner.scan()
    subject, = report.subjects
    assert subject.home_variable == "CLAUDE_CONFIG_DIR"
    assert subject.mcp_server_count == 0
    assert not report.findings
    assert_private(report, local)


def test_cross_scope_duplicates_are_counted_without_names(local):
    project = local / "project"
    project.mkdir()
    write_source("cursor", json.dumps({"mcpServers": {CANARY: {}, "only-user": {}}}))
    write_source(
        "cursor", json.dumps({"mcpServers": {CANARY: {}}}), project, "project"
    )
    report = scanner.scan(project)
    subject, = report.subjects
    assert subject.cross_scope_duplicate_server_count == 1
    assert subject.documented_precedence == ["project", "user"]
    assert subject.effective_configuration_status == NOT_ASSESSED
    assert "only-user" not in json.dumps(report.to_dict())
    assert_private(report, local)


@pytest.mark.parametrize("label", ["conduct", "conduct-guard", "conductguard"])
def test_conduct_server_label_never_implies_protection(local, monkeypatch, label):
    monkeypatch.setattr(discovery.shutil, "which", lambda name: "/bin/" + name)
    write_source("cursor", json.dumps({"mcpServers": {label: {"command": "conduct"}}}))
    report = scanner.scan()
    subject, = report.subjects
    assert subject.protection_status == "unverified"
    assert subject.configuration_status == ConfigurationStatus.DETECTED
    assert "authorized" not in json.dumps(report.to_dict())
    assert_private(report, local)


def test_unknown_operating_system_is_unsupported_partial_coverage(local, monkeypatch):
    monkeypatch.setattr(scanner.sys, "platform", "freebsd14")
    write_source("codex", "")
    monkeypatch.setattr(scanner, "read_document", lambda _: pytest.fail("parsed"))
    report = scanner.scan()
    subject, = report.subjects
    assert subject.framework == "codex"
    assert subject.configuration_status == ConfigurationStatus.INCOMPLETE
    assert {issue.code for issue in report.issues} == {IssueCode.UNSUPPORTED_PLATFORM}
    assert report.status == ScanStatus.PARTIAL
