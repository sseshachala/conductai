"""Finding confidence, manual fixes, assessment summary, Markdown and the report schema (#2695)."""

import json
from pathlib import Path

import jsonschema
import pytest
from conduct_cli.local_scan import cli
from conduct_cli.local_scan import constants as C
from conduct_cli.local_scan import finding_constants as F
from conduct_cli.local_scan import inventory_constants as I
from conduct_cli.local_scan import permission_constants as P
from conduct_cli.local_scan.assessment import assess, report_schema_text
from conduct_cli.local_scan.constants import IssueCode, Rule, ScanStatus, Severity
from conduct_cli.local_scan.finding_constants import (
    ConfidenceBasis,
    FindingConfidence,
)
from conduct_cli.local_scan.models import Finding, ScanIssue, ScanReport
from conduct_cli.local_scan.scanner import scan
from conduct_cli.mcp_client_config import managed_entry
from conduct_cli.tool_adapters import ADAPTERS
from conduct_cli.tool_catalog import TOOLS

CANARY = "synthetic-private-canary-do-not-emit"
TOKEN = "sk-live-0123456789abcdefSECRET"
SCHEMA = json.loads(report_schema_text())
GUARD_FAMILIES = ("AGENT-", "PERM-")
NO_SCORE_KEYS = ("score", "grade", "percent", "rating", "certified")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    return tmp_path


def write(tool, document, scope="user"):
    path = next(s.path for s in ADAPTERS[tool].mcp_sources() if s.scope == scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = document if isinstance(document, str) else json.dumps(document)
    path.write_text(text, encoding="utf-8")


def risky_fixture():
    write(
        "cursor",
        {
            "mcpServers": {
                CANARY: {
                    "url": f"http://{CANARY}.invalid/mcp",
                    "headers": {"Authorization": f"Bearer {TOKEN}"},
                },
                "pkg": {"command": "npx", "args": ["-y", f"@{CANARY}/pkg"]},
                "remote": {"url": f"https://{CANARY}.invalid/mcp"},
            }
        },
    )
    write(
        "claude-code",
        {"permissions": {"defaultMode": "bypassPermissions", "allow": ["mcp__*", "mcp__gh__run_shell"]}},
        scope="legacy-user",
    )
    write("claude-code", {"mcpServers": {"gh": {"command": "npx", "args": ["gh@1.0.0"]}}})


def payload(report):
    data = report.to_dict()
    data["protection_guidance"] = cli.protection_steps(report)
    return json.loads(json.dumps(data))


def keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys(item)


def test_every_rule_has_metadata_limits_and_manual_steps():
    assert set(F.RULE_METADATA) == set(Rule)
    assert set(F.FIX_STEPS) == set(Rule)
    report = ScanReport("s", "t")
    report.findings = [
        Finding(rule, Severity.LOW, "t", "r", "agent-1", "src", "user") for rule in Rule
    ]
    assess(report)
    for finding in report.findings:
        assert finding.rule_version >= 1
        assert finding.ruleset_version == C.RULESET_VERSION
        assert finding.limitation
        assert finding.fix.automatic is False
        assert finding.fix.steps[-1] == F.RERUN_STEP
        assert finding.fix.docs_url.endswith("#fixing-findings")


def test_positive_fixture_carries_confidence_version_and_fixes(home):
    risky_fixture()
    report = scan()
    by_rule = {f.rule_id: f for f in report.findings}
    assert {
        Rule.INLINE_CREDENTIAL,
        Rule.INSECURE_TRANSPORT,
        Rule.REMOTE_WITHOUT_DECLARED_AUTH,
        Rule.UNPINNED_PACKAGE,
        Rule.BYPASSED_APPROVAL,
        Rule.CROSS_SERVER_WILDCARD,
        Rule.EXCESSIVE_AUTHORITY,
        Rule.HIGH_RISK_TOOLS_UNAPPROVED,
    } <= set(by_rule)
    # Weak evidence is labelled as such, consistently across rule families.
    assert by_rule[Rule.REMOTE_WITHOUT_DECLARED_AUTH].confidence == FindingConfidence.LOW
    assert (
        by_rule[Rule.REMOTE_WITHOUT_DECLARED_AUTH].confidence_basis
        == ConfidenceBasis.ABSENCE_OF_EVIDENCE
    )
    assert by_rule[Rule.HIGH_RISK_TOOLS_UNAPPROVED].confidence == FindingConfidence.LOW
    assert (
        by_rule[Rule.HIGH_RISK_TOOLS_UNAPPROVED].confidence_basis
        == ConfidenceBasis.NAME_HEURISTIC
    )
    assert by_rule[Rule.INSECURE_TRANSPORT].confidence == FindingConfidence.HIGH
    for finding in report.findings:
        command = finding.fix.guard_command
        if finding.rule_id.value.startswith(GUARD_FAMILIES):
            assert command == "conduct guard tool setup --tool claude-code"
            assert "does not change the setting" in finding.fix.guard_note
        else:
            # Configuration hygiene is fixed in the file; Guard setup is not offered as a fix.
            assert command is None


def test_guard_link_is_verify_only_when_conduct_entry_is_configured(home):
    write(
        "claude-code",
        {"permissions": {"defaultMode": "bypassPermissions"}},
        scope="legacy-user",
    )
    write(
        "claude-code",
        {"mcpServers": {"conduct": managed_entry("https://api.example.invalid/guard/mcp")}},
    )
    report = scan()
    finding = next(f for f in report.findings if f.rule_id == Rule.BYPASSED_APPROVAL)
    assert finding.fix.guard_command == "conduct guard tool verify --tool claude-code"
    client = report.assessment.clients[0]
    assert client.conduct_entry_configured is True
    assert client.protection_status == "unverified"


def test_guard_commands_name_only_supported_clients():
    for tool in ADAPTERS:
        assert tool in TOOLS


def test_assessment_counts_coverage_and_has_no_score(home):
    risky_fixture()
    report = scan()
    summary = report.assessment
    assert summary.coverage == ScanStatus.COMPLETE
    assert summary.finding_count == len(report.findings)
    assert sum(summary.by_severity.values()) == summary.finding_count
    assert sum(summary.by_confidence.values()) == summary.finding_count
    assert sum(summary.by_rule.values()) == summary.finding_count
    assert list(summary.by_severity) == ["high", "medium", "low"]
    clients = {c.framework: c for c in summary.clients}
    assert clients["claude-code"].highest_severity == Severity.HIGH
    assert clients["cursor"].highest_severity == Severity.HIGH
    assert sum(c.finding_count for c in summary.clients) == summary.finding_count
    assert "not a security score" in summary.statement
    assert list(summary.not_assessed) == list(F.CoverageGap)
    for key in keys(payload(report)):
        assert not any(word in key.lower() for word in NO_SCORE_KEYS)


def test_clean_configuration_is_not_called_secure(home):
    write("cursor", {"mcpServers": {"local": {"command": "node", "args": ["server.js"]}}})
    report = scan()
    assert report.findings == []
    summary = report.assessment
    assert summary.finding_count == 0
    assert summary.clients[0].highest_severity is None
    assert "no findings does not mean secure" in summary.statement
    jsonschema.validate(payload(report), SCHEMA)


def test_partial_coverage_is_distinguished_per_client(home):
    write("cursor", "{not json")
    write("windsurf", {"mcpServers": {"ok": {"command": "node"}}})
    report = scan()
    assert report.assessment.coverage == ScanStatus.PARTIAL
    assert report.assessment.coverage_issues == {IssueCode.CONFIG_UNREADABLE.value: 1}
    clients = {c.framework: c.coverage for c in report.assessment.clients}
    assert clients == {"cursor": ScanStatus.PARTIAL, "windsurf": ScanStatus.COMPLETE}
    jsonschema.validate(payload(report), SCHEMA)


def test_schema_is_valid_and_enums_track_the_code():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    defs = SCHEMA["$defs"]

    def values(enum):
        return [m.value for m in enum]

    assert defs["rule_id"]["enum"] == values(Rule)
    assert defs["severity"]["enum"] == values(Severity)
    assert defs["scan_status"]["enum"] == values(ScanStatus)
    assert defs["confidence"]["enum"] == values(FindingConfidence)
    assert defs["confidence_basis"]["enum"] == values(ConfidenceBasis)
    assert defs["issue"]["properties"]["code"]["enum"] == values(IssueCode)
    assert defs["assessment"]["properties"]["not_assessed"]["items"]["enum"] == values(F.CoverageGap)
    server = defs["mcp_server"]["properties"]
    assert server["transport"]["enum"] == values(I.Transport)
    assert server["auth_evidence"]["items"]["enum"] == values(I.AuthEvidence)
    authority = defs["server_authority"]["properties"]
    assert authority["unknowns"]["items"]["enum"] == values(P.Unknown)
    assert authority["recommendations"]["items"]["enum"] == values(P.Recommendation)
    assert defs["client_authority"]["properties"]["authority_level"]["enum"] == values(P.AuthorityLevel)
    assert SCHEMA["properties"]["schema_version"]["const"] == C.SCHEMA_VERSION
    report = ScanReport("s", "t")
    assert set(SCHEMA["required"]) == set(payload(assess(report)))


def test_risky_report_validates_and_schema_rejects_automatic_fixes(home):
    risky_fixture()
    data = payload(scan())
    jsonschema.validate(data, SCHEMA)
    data["findings"][0]["fix"]["automatic"] = True
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(data, SCHEMA)


def test_failed_scan_report_validates(home, monkeypatch, capsys):
    def boom(*_args):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(cli, "scan", boom)
    with pytest.raises(SystemExit):
        cli.main(["--format", "json"])
    data = json.loads(capsys.readouterr().out)
    jsonschema.validate(data, SCHEMA)
    assert data["assessment"]["coverage"] == "failed"
    assert data["assessment"]["coverage_issues"] == {"scan_failed": 1}


@pytest.mark.parametrize("output_format", ["json", "text", "markdown"])
def test_rendered_reports_are_redacted(home, capsys, output_format):
    risky_fixture()
    cli._render(scan(), output_format)
    rendered = capsys.readouterr().out
    for value in (CANARY, TOKEN, str(home), "Authorization"):
        assert value not in rendered
    assert "Manual fix" in rendered or '"fix"' in rendered
    assert "MCP-003" in rendered


def test_markdown_report_sections_and_reproducibility(home, capsys):
    risky_fixture()
    outputs = []
    for _ in range(2):
        report = scan()
        cli._render(report, "markdown")
        text = capsys.readouterr().out
        outputs.append(text.replace(report.scan_id, "ID").replace(report.completed_at, "T"))
    assert outputs[0] == outputs[1]
    text = outputs[0]
    for heading in ("# ConductAI local scan report", "## Assessment summary", "## Findings"):
        assert heading in text
    assert "| Severity | Rule | Confidence | Title | Location |" in text
    assert "Manual fix (not applied by this scan):" in text
    assert "Guard (optional): `conduct guard tool setup --tool claude-code`" in text
    assert "not a security score" in text


def test_text_report_shows_summary_and_fix(home, capsys):
    risky_fixture()
    cli._render(scan(), "text")
    text = capsys.readouterr().out
    assert "Assessment summary:" in text
    assert "confidence low (absence of evidence)" in text
    assert "confidence low (name heuristic)" in text
    assert "Manual fix (not applied by this scan):" in text
    assert F.RERUN_STEP in text


def test_schema_flag_prints_the_bundled_schema(capsys):
    assert cli.main(["--schema"]) == C.EXIT_SUCCESS
    assert json.loads(capsys.readouterr().out) == SCHEMA


def test_scan_never_changes_configuration(home):
    risky_fixture()
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    scan()
    after = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert before == after
