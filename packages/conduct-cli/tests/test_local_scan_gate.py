"""CI exit gate: --fail-on severity threshold and --ignore-rule."""

import argparse
import json

import pytest

from conduct_cli.local_scan.constants import Rule, Severity
from conduct_cli.local_scan.gate import gating_findings, rule_id, threshold
from test_local_scan_entrypoint import run_scan

# Plain-HTTP remote endpoint: MCP-002 (high) plus MCP-003 (low, no declared auth).
REMOTE_HTTP = '{"mcpServers":{"example":{"url":"http://remote.invalid/mcp"}}}'


class _F:
    """Minimal finding stand-in carrying only what the gate reads."""

    def __init__(self, rule, severity):
        self.rule_id, self.severity = rule, severity


def test_threshold_resolution():
    assert threshold(None, False) is None
    assert threshold(None, True) is Severity.LOW
    assert threshold("high", False) is Severity.HIGH
    assert threshold("medium", True) is Severity.MEDIUM


def test_gating_respects_threshold_and_ignores():
    findings = [_F(Rule.INSECURE_TRANSPORT, Severity.HIGH), _F(Rule.UNPINNED_PACKAGE, Severity.MEDIUM)]
    assert gating_findings(findings, None, []) == []
    assert len(gating_findings(findings, Severity.LOW, [])) == 2
    assert [f.rule_id for f in gating_findings(findings, Severity.HIGH, [])] == [Rule.INSECURE_TRANSPORT]
    assert gating_findings(findings, Severity.HIGH, ["MCP-002"]) == []


def test_rule_id_validation():
    assert rule_id("mcp-004") == "MCP-004"
    with pytest.raises(argparse.ArgumentTypeError):
        rule_id("MCP-999")


def test_fail_on_high_ignores_low_findings_but_fails_high(tmp_path):
    result = run_scan(tmp_path, ["scan", "--format", "json", "--fail-on", "high"], REMOTE_HTTP)
    assert result.returncode == 1
    rules = {f["rule_id"] for f in json.loads(result.stdout)["findings"]}
    assert {"MCP-002", "MCP-003"} <= rules


def test_ignored_rules_still_reported_but_do_not_fail(tmp_path):
    result = run_scan(
        tmp_path,
        ["scan", "--format", "json", "--fail-on-findings",
         "--ignore-rule", "MCP-002", "--ignore-rule", "mcp-003"],
        REMOTE_HTTP,
    )
    assert result.returncode == 0, result.stderr
    rules = {f["rule_id"] for f in json.loads(result.stdout)["findings"]}
    assert {"MCP-002", "MCP-003"} <= rules


def test_unknown_rule_is_an_argument_error(tmp_path):
    result = run_scan(tmp_path, ["scan", "--fail-on-findings", "--ignore-rule", "NOPE-1"])
    assert result.returncode == 2


def test_without_fail_flags_findings_exit_zero(tmp_path):
    result = run_scan(tmp_path, ["scan", "--format", "json", "--ignore-rule", "MCP-002"], REMOTE_HTTP)
    assert result.returncode == 0
